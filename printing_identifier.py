"""Use collector text and cached artwork to rank Magic printings."""

import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse

import cv2
import imagehash
import numpy as np
import pytesseract
import requests
from PIL import Image, UnidentifiedImageError

import config


# Each Tesseract call is a separate process, so several images can be read at once.
# One thread each: by itself every call starts four, and they then wait for each other.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")
_ocr_pool = ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4),
                               thread_name_prefix="ocr")


def ocr_all(images, tesseract_config):
    """Read every image with Tesseract in parallel; results keep the input order."""
    images = list(images)
    if len(images) < 2:
        return [pytesseract.image_to_string(image, lang="eng", config=tesseract_config)
                for image in images]
    return list(_ocr_pool.map(
        lambda image: pytesseract.image_to_string(image, lang="eng", config=tesseract_config),
        images,
    ))


def read_collector_text(card_image):
    height, width = card_image.shape[:2]
    left, top, right, bottom = config.COLLECTOR_OCR_REGION
    crop = card_image[int(top * height):int(bottom * height),
                      int(left * width):int(right * width)]
    if crop.size == 0:
        raise ValueError("The configured collector text region is empty.")
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    scale = config.COLLECTOR_OCR_SCALE * config.CARD_WIDTH / width
    gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    _, thresholded = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    try:
        return ocr_all((gray, thresholded), "--psm 6")
    except (pytesseract.TesseractError, pytesseract.TesseractNotFoundError) as error:
        raise RuntimeError(f"Collector text OCR failed: {error}") from error


def normalize_collector_number(number):
    number = number.upper()
    match = re.fullmatch(r"0*(\d+)([A-Z]*)", number)
    if match:
        return str(int(match.group(1))) + match.group(2)
    return number


def matches_collector_text(readings, set_code, collector_number):
    """Require the exact set and collector number in one OCR reading."""
    expected_set = set_code.upper()
    expected_number = normalize_collector_number(collector_number)
    for reading in readings:
        tokens = re.findall(r"[A-Z0-9]+(?:-[A-Z0-9]+)*", reading.upper())
        if expected_set in tokens and any(
            normalize_collector_number(token) == expected_number for token in tokens
        ):
            return True
    return False


def reads_set_code(readings, set_code):
    """The set code before the language, as printed on newer cards: FDN . EN."""
    pattern = rf"\b{re.escape(set_code.upper())}\W{{1,4}}EN\b"
    return any(re.search(pattern, reading.upper()) for reading in readings)


def reference_details(database_path, ids):
    with closing(sqlite3.connect(database_path)) as connection:
        return reference_details_from_connection(connection, ids)


def reference_details_from_connection(connection, ids):
    details = {}
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        rows = connection.execute(
            "SELECT scryfall_id, name, set_code, set_name, collector_number, "
            "layout, art_image_url, normal_image_url, card_faces, promo, game FROM reference_cards "
            f"WHERE scryfall_id IN ({placeholders})",
            batch,
        )
        for card_id, name, set_code, set_name, number, layout, art, normal, faces, promo, game in rows:
            faces = json.loads(faces)
            urls = [art] if art else []
            urls.extend(
                face.get("image_uris", {}).get("art_crop")
                for face in faces
                if face.get("image_uris", {}).get("art_crop")
            )
            normal_urls = [normal] if normal else []
            normal_urls.extend(
                face.get("image_uris", {}).get("normal")
                for face in faces
                if face.get("image_uris", {}).get("normal")
            )
            image_pairs = []
            if art:
                image_pairs.append((art, normal))
            for face in faces:
                face_images = face.get("image_uris", {})
                if face_images.get("art_crop"):
                    image_pairs.append((face_images["art_crop"], face_images.get("normal")))
            details[card_id] = {
                "name": name, "set_code": set_code, "set_name": set_name,
                "collector_number": number, "layout": layout, "art_urls": urls,
                "normal_urls": normal_urls,
                "image_pairs": image_pairs,
                "promo": bool(promo), "game": game,
            }
    missing = set(ids) - details.keys()
    if missing:
        raise RuntimeError(f"{len(missing)} candidate printing(s) missing from the reference database.")
    return details


def rgb_signature(image, size=8):
    """The colour layout with the camera's brightness, contrast and colour cast removed.

    Each channel is centred and scaled on its own (a grey-world white balance), so
    a dim, washed-out or tinted webcam image still lines up with Scryfall's scan.
    """
    pixels = np.asarray(image.convert("RGB").resize((size, size), Image.Resampling.BOX),
                        dtype=np.float32).reshape(-1, 3)
    pixels = pixels - pixels.mean(axis=0)
    return pixels / np.maximum(pixels.std(axis=0), 1.0)


def rgb_similarity(first, second):
    """How well two colour layouts agree: 1 for the same, 0 for unrelated or opposite."""
    first, second = np.ravel(first), np.ravel(second)
    norm = float(np.linalg.norm(first) * np.linalg.norm(second))
    if norm == 0:
        return 0.0
    return float(np.clip(np.dot(first, second) / norm, 0, 1))


def card_art_features(card_image, layout):
    if layout == "split":
        images = [cv2.rotate(card_image, rotation) for rotation in
                  (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE)]
        region = config.SPLIT_ART_REGION
    elif layout in ("normal", "transform", "modal_dfc", "reversible_card"):
        images = [card_image]
        region = config.ART_OCR_REGION
    else:
        return []
    result = []
    for index, image in enumerate(images):
        height, width = image.shape[:2]
        full = card_image if index == 0 else cv2.rotate(card_image, cv2.ROTATE_180)
        full = Image.fromarray(cv2.cvtColor(full, cv2.COLOR_BGR2RGB))
        regions = [region] if layout == "split" else [region, config.SLEEVE_ART_REGION]
        for left, top, right, bottom in regions:
            crop = image[int(top * height):int(bottom * height),
                         int(left * width):int(right * width)]
            if crop.size == 0:
                raise ValueError("The configured artwork region is empty.")
            art = Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))
            result.append((imagehash.phash(art), rgb_signature(art), rgb_signature(full)))
    return result


class ArtCache:
    last_request = None

    def __init__(self, directory):
        self.directory = Path(directory)
        self.downloads = 0
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": config.SCRYFALL_USER_AGENT, "Accept": "image/*"}
        )

    def close(self):
        self.session.close()

    def get_hash(self, url):
        image = self.get_image(url)
        return imagehash.phash(image) if image is not None else None

    def get_image(self, url, host="cards.scryfall.io"):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != host:
            raise ValueError(f"Artwork URL is not an HTTPS image URL on {host}.")
        path = self.directory / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".jpg")
        if path.is_file():
            with Image.open(path) as image:
                return image.convert("RGB")
        if self.downloads >= config.ART_MAX_DOWNLOADS_PER_SCAN:
            return None
        if ArtCache.last_request is not None:
            delay = config.SCRYFALL_REQUEST_DELAY_SECONDS - (time.monotonic() - ArtCache.last_request)
            if delay > 0:
                time.sleep(delay)
        ArtCache.last_request = time.monotonic()
        self.downloads += 1
        options = {} if host == "cards.scryfall.io" else {"headers": {"User-Agent": config.RIOT_USER_AGENT}}
        with self.session.get(url, timeout=(10, 20), stream=True, allow_redirects=False,
                              **options) as response:
            response.raise_for_status()
            if response.is_redirect:
                raise ValueError("The artwork request unexpectedly redirected.")
            content = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                content.extend(chunk)
                if len(content) > 5 * 1024 * 1024:
                    raise ValueError("The artwork image exceeds the size limit.")
        with Image.open(io.BytesIO(content)) as image:
            result = image.convert("RGB")
        self.directory.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return result


def rank_printings(card_image, name_matches, database_path, art_confirmation=False, trace=None):
    """Rank candidate printings. With art_confirmation (the title was read), a close
    artwork match that no other printing comes near confirms the card."""
    if not name_matches:
        return []
    details = reference_details(database_path, [card_id for card_id, _ in name_matches])
    readings = read_collector_text(card_image)
    exact_ids = {
        card_id for card_id, _ in name_matches
        if matches_collector_text(
            readings, details[card_id]["set_code"], details[card_id]["collector_number"]
        )
    }
    if len(exact_ids) == 1:
        # 97 and 97★ are different foils of one card, and the star is too small to be read: ask.
        read = details[next(iter(exact_ids))]
        exact_ids |= {card_id for card_id, _ in name_matches
                      if details[card_id]["set_code"] == read["set_code"]
                      and re.sub(r"\W", "", details[card_id]["collector_number"]) == read["collector_number"]}
    scores = {card_id: score * 0.45 for card_id, score in name_matches}
    if exact_ids:
        for card_id, score in name_matches:
            if card_id in exact_ids:
                scores[card_id] = score * (0.93 if len(exact_ids) == 1 else 0.75)
                if art_confirmation and len(exact_ids) == 1 and score >= config.PRINT_CONFIRM_MIN_NAME:
                    scores[card_id] = max(scores[card_id], config.PRINT_CONFIRMED_SCORE)
    else:
        evidence = compare_artwork(card_image, name_matches, details, scores)
        sets_read = {details[card_id]["set_code"] for card_id, _ in name_matches
                     if reads_set_code(readings, details[card_id]["set_code"])}
        chosen = (confirm_by_artwork(name_matches, details, evidence, scores, sets_read)
                  if art_confirmation else None)
        if trace is not None:
            trace["evidence"] = evidence
            trace["confirmed"] = chosen
    if trace is not None:
        trace["collector_match"] = bool(exact_ids)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def compare_artwork(card_image, name_matches, details, scores):
    if not 0 <= config.ART_RGB_WEIGHT <= 1:
        raise ValueError("ART_RGB_WEIGHT must be between 0 and 1.")
    cache = ArtCache(config.ART_CACHE_DIR)
    features = {}
    limited = False
    unavailable = False
    color_incomplete = False
    primary_matched = False
    sleeve_scores = {}
    evidence = {}  # card_id -> (closest artwork distance, -its colour agreement)
    try:
        for card_id, name_score in name_matches:
            card = details[card_id]
            layout = card["layout"]
            if layout not in features:
                features[layout] = card_art_features(card_image, layout)
            if not features[layout] or not card["image_pairs"]:
                unavailable = True
                continue
            for url, normal_url in card["image_pairs"]:
                reference_art = cache.get_image(url)
                if reference_art is None:
                    limited = True
                    continue
                reference_hash = imagehash.phash(reference_art)
                reference_color = rgb_signature(reference_art)
                primary_count = 2 if layout == "split" else 1
                for local_hash, art_color, _ in features[layout][primary_count:]:
                    distance = local_hash - reference_hash
                    if distance <= config.ART_HASH_MAX_DISTANCE:
                        similarity = (1 - config.ART_RGB_WEIGHT) * (1 - distance / 64)
                        similarity += config.ART_RGB_WEIGHT * rgb_similarity(art_color, reference_color)
                        score = name_score * (0.5 + 0.2 * similarity)
                        sleeve_scores[card_id] = max(sleeve_scores.get(card_id, 0), score)
                for local_hash, art_color, _ in features[layout][:primary_count]:
                    found = (int(local_hash - reference_hash),
                             -rgb_similarity(art_color, reference_color))
                    if card_id not in evidence or found < evidence[card_id]:
                        evidence[card_id] = found
                eligible = [
                    (local_hash - reference_hash, art_color, full_color)
                    for local_hash, art_color, full_color in features[layout][:primary_count]
                    if local_hash - reference_hash <= config.ART_HASH_MAX_DISTANCE
                ]
                if not eligible:
                    continue
                normal_color = None
                normal_error = None
                if normal_url:
                    try:
                        normal_image = cache.get_image(normal_url)
                    except (requests.RequestException, OSError, ValueError, UnidentifiedImageError) as error:
                        normal_error = error
                        normal_image = None
                    if normal_image is None:
                        if normal_error is None:
                            limited = True
                    else:
                        normal_color = rgb_signature(normal_image)
                if normal_color is None:
                    color_incomplete = True
                for distance, art_color, full_color in eligible:
                    color = rgb_similarity(art_color, reference_color)
                    if normal_color is not None:
                        color = (color + rgb_similarity(full_color, normal_color)) / 2
                    similarity = (1 - config.ART_RGB_WEIGHT) * (1 - distance / 64)
                    similarity += config.ART_RGB_WEIGHT * color
                    score = name_score * (0.5 + 0.2 * similarity)
                    primary_matched = True
                    scores[card_id] = max(scores[card_id], score)
                if normal_error is not None:
                    raise normal_error
    except (requests.RequestException, OSError, ValueError, UnidentifiedImageError) as error:
        print(f"Warning: artwork comparison incomplete: {error}", file=sys.stderr, flush=True)
    finally:
        cache.close()
    if not primary_matched:
        for card_id, score in sleeve_scores.items():
            scores[card_id] = max(scores[card_id], score)
    if limited:
        print(
            "Warning: artwork download limit reached; some candidates were not compared.",
            file=sys.stderr, flush=True,
        )
    if unavailable:
        print(
            "Warning: some candidates have no supported artwork for comparison.",
            file=sys.stderr, flush=True,
        )
    if color_incomplete:
        print(
            "Warning: some full-card images were unavailable; compared artwork colors only.",
            file=sys.stderr, flush=True,
        )
    return {card_id: (distance, -color) for card_id, (distance, color) in evidence.items()}


# Layouts whose artwork position is reliable enough to confirm a card.
CONFIRMABLE_LAYOUTS = ("normal", "transform", "modal_dfc", "reversible_card")


def _confirm_limits(layout):
    """(max distance, min colour, hash gap, colour gap) for confirming this layout."""
    if layout in CONFIRMABLE_LAYOUTS:
        return (config.ART_CONFIRM_MAX_DISTANCE, config.ART_CONFIRM_MIN_COLOR,
                config.ART_CONFIRM_MIN_GAP, config.ART_CONFIRM_COLOR_GAP)
    if layout == "split" and config.ART_CONFIRM_ROOMS:
        # The sideways art crop is loose, so shape can't separate Rooms; colour must.
        return (config.ROOM_CONFIRM_MAX_DISTANCE, config.ROOM_CONFIRM_MIN_COLOR,
                None, config.ROOM_CONFIRM_COLOR_GAP)
    return None


def confirm_by_artwork(name_matches, details, evidence, scores, sets_read=()):
    """Raise one printing to a confident score when its artwork clearly matches.

    evidence: card_id -> (artwork hash distance of 64, colour agreement 0-1).
    The artwork's shape and its colours must both match, which unrelated art
    doesn't (20+ bits apart; colour about 0). Every comparable candidate must
    have been compared, and none with other art may come close. Printings that
    share the art (reprints, promo copies) tie; if exactly one of them is a
    regular set printing, or the only one from the set whose code was read
    (sets_read), it is chosen, otherwise the choice stays with the user.
    """
    comparable = [card_id for card_id, _ in name_matches
                  if details[card_id]["layout"] in (*CONFIRMABLE_LAYOUTS, "split")
                  and details[card_id]["image_pairs"]]
    if not comparable or any(card_id not in evidence for card_id in comparable):
        return None
    best = min(comparable, key=lambda card_id: (evidence[card_id][0], -evidence[card_id][1]))
    best_distance, best_color = evidence[best]
    limits = _confirm_limits(details[best]["layout"])
    if limits is None:
        return None
    max_distance, min_color, hash_gap, color_gap = limits
    if best_distance > max_distance or best_color < min_color:
        return None
    same_art, rivals = [], []
    for card_id in comparable:
        distance, color = evidence[card_id]
        if (distance - best_distance <= config.ART_SAME_ART_TOLERANCE
                and abs(color - best_color) <= config.ART_SAME_COLOR_TOLERANCE):
            same_art.append(card_id)
        elif ((hash_gap is not None and distance - best_distance < hash_gap)
              or color > best_color - color_gap):
            rivals.append(card_id)
    if rivals:
        return None
    if any(_confirm_limits(details[card_id]["layout"]) is None for card_id in same_art):
        return None
    score = config.ART_CONFIRMED_SCORE - 0.002 * best_distance
    if details[best]["layout"] == "split":
        score -= 0.015
    if len(same_art) > 1:
        regular = [card_id for card_id in same_art if not details[card_id].get("promo")]
        if len(regular) != 1 and len(sets_read) == 1:
            regular = [card_id for card_id in regular if details[card_id]["set_code"] in sets_read]
        if len(regular) != 1:
            return None
        chosen = regular[0]
        score -= 0.01  # promo copies with the same art stay possible, below the margin
    else:
        chosen = best
    scores[chosen] = max(scores[chosen], score)
    return chosen
