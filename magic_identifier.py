"""Magic name recognition. Scores are not exact-printing confidence."""

import json
import os
import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import cv2
import numpy as np
import pytesseract
from rapidfuzz import fuzz, process

import config
from printing_identifier import ocr_all, rank_printings


def normalize_name(name):
    return " ".join(re.sub(r"[^\w]+", " ", name.casefold()).split())


def tesseract_path():
    if config.TESSERACT_CMD:
        path = Path(config.TESSERACT_CMD)
        if not path.is_file():
            raise RuntimeError(f"Tesseract executable not found: {path}")
        return str(path)
    executable = shutil.which("tesseract")
    if executable:
        return executable
    path = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
    if path.is_file():
        return str(path)
    raise RuntimeError(
        "Tesseract not found. Install Tesseract with English data, "
        "or set TESSERACT_CMD in config.py. See README.md."
    )


def sharpen_text(gray, sigma, amount):
    """Undo camera blur, spread the tones out and make the letters dark, the way Tesseract reads best."""
    sharp = cv2.addWeighted(gray, 1 + amount, cv2.GaussianBlur(gray, (0, 0), sigma), -amount, 0)
    low, high = np.percentile(sharp, (2, 98))
    sharp = np.clip((sharp.astype(np.float32) - low) * 255 / max(high - low, 1), 0, 255).astype(np.uint8)
    return 255 - sharp if np.median(sharp) < 0.45 * 255 else sharp


def read_titles(card_image, region_coordinates=None, contrast_only=False, scale=None):
    if card_image is None or card_image.size == 0:
        raise ValueError("The card image is empty.")
    height, width = card_image.shape[:2]
    left, top, right, bottom = (
        config.NAME_OCR_REGION if region_coordinates is None else region_coordinates
    )

    def crop(card_width, lower=0.0):
        """The title in grey, as large as on a card picture this wide."""
        region = card_image[int((top + lower) * height):int((bottom + lower) * height),
                            int(left * width):int(right * width)]
        if region.size == 0:
            raise ValueError("The configured title region is empty.")
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        size = card_width / width
        return gray if size == 1 else cv2.resize(gray, None, fx=size, fy=size, interpolation=cv2.INTER_CUBIC)

    upright_width = min(width, height)  # split titles are read from a card turned sideways
    if scale is None:
        scale = config.NAME_OCR_SCALE
    scaled = crop(width * scale * config.CARD_WIDTH / upright_width)
    if contrast_only:
        images = [cv2.createCLAHE(clipLimit=limit, tileGridSize=(8, 8)).apply(scaled)
                  for limit in (3.0, 5.0)]
    else:
        # Measured on 125 hard webcam pictures: these four together read more titles than plain enlarging.
        sharp_width = width * config.READING_WIDTH / upright_width
        gray = crop(sharp_width)
        _, thresholded = cv2.threshold(
            sharpen_text(gray, 4, 2.5), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )
        contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(scaled)
        images = (sharpen_text(gray, 5, 3.0), thresholded, contrast,
                  sharpen_text(crop(sharp_width, 0.01), 4, 2.5))
    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    try:
        return [text.strip() for text in ocr_all(images, "--psm 7")]
    except pytesseract.TesseractError as error:
        raise RuntimeError(f"Tesseract OCR failed: {error}") from error
    except pytesseract.TesseractNotFoundError as error:
        raise RuntimeError(f"Tesseract executable could not be started: {error}") from error


def read_rules(card_image):
    height, width = card_image.shape[:2]
    left, top, right, bottom = config.RULES_OCR_REGION
    crop = card_image[int(top * height):int(bottom * height),
                      int(left * width):int(right * width)]
    if crop.size == 0:
        raise ValueError("The configured rules text region is empty.")
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    sharpened = cv2.addWeighted(gray, 3.0, cv2.GaussianBlur(gray, (0, 0), 2.0), -2.0, 0)
    contrast = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gray)
    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    try:
        return [text.strip() for text in ocr_all((sharpened, contrast), "--psm 6")]
    except (pytesseract.TesseractError, pytesseract.TesseractNotFoundError) as error:
        raise RuntimeError(f"Rules text OCR failed: {error}") from error


class MagicIdentifier:
    def __init__(self, database_path):
        if not Path(database_path).is_file():
            raise RuntimeError("Reference database not found. Run scryfall_import.py first.")
        self.database_path = database_path
        self.names = {}
        self.split_names = ({}, {})
        self.printing_names = {}
        with closing(sqlite3.connect(database_path)) as connection:
            rows = connection.execute(
                "SELECT scryfall_id, name, card_faces, layout FROM reference_cards "
                "WHERE game = 'magic' AND lang = 'en'"
            )
            for printing_id, name, faces_json, layout in rows:
                self.printing_names[printing_id] = name
                faces = json.loads(faces_json)
                aliases = {name, *name.split(" // ")}
                aliases.update(face["name"] for face in faces if face.get("name"))
                for alias in aliases:
                    normalized = normalize_name(alias)
                    if normalized:
                        self.names.setdefault(normalized, []).append(printing_id)
                if layout == "split":
                    face_names = [face.get("name", "") for face in faces]
                    if len(face_names) < 2:
                        face_names = name.split(" // ")
                    for index, face_name in enumerate(face_names[:2]):
                        normalized = normalize_name(face_name)
                        if normalized:
                            self.split_names[index].setdefault(normalized, []).append(printing_id)
        if not self.names:
            raise RuntimeError("No English Magic reference cards found. Run scryfall_import.py first.")

    def rank_readings(self, readings, names):
        scores_by_printing = {}
        for reading in readings:
            query = normalize_name(reading)
            if len(query.replace(" ", "")) < config.NAME_MATCH_MIN_LENGTH:
                continue
            aliases = process.extract(
                query, names.keys(), scorer=fuzz.ratio,
                score_cutoff=config.NAME_MATCH_SCORE_CUTOFF,
                limit=config.NAME_MATCH_MAX_NAMES,
            )
            reading_scores = {}
            for alias, score, _ in aliases:
                for printing_id in names[alias]:
                    reading_scores[printing_id] = max(
                        reading_scores.get(printing_id, 0), score / 100
                    )
            for printing_id, score in reading_scores.items():
                scores_by_printing.setdefault(printing_id, []).append(score)

        matches = []
        for printing_id, scores in scores_by_printing.items():
            score = max(scores) * (0.85 + 0.15 * len(scores) / len(readings))
            if score >= config.NAME_MATCH_MIN_COMBINED_SCORE:
                matches.append((printing_id, score))
        return sorted(matches, key=lambda item: (-item[1], item[0]))

    def identify_names(self, card_image):
        """Return printing IDs ranked by name similarity and OCR agreement."""
        self.names_method = "title"
        matches = self.rank_readings(read_titles(card_image), self.names)
        if matches:
            return matches

        if all(self.split_names):
            self.names_method = "split_title"
            matches = self.identify_split_names(card_image)
            if matches:
                return matches

        self.names_method = "sleeve_title"

        sleeve_matches = self.rank_readings(
            read_titles(card_image, config.SLEEVE_NAME_OCR_REGION), self.names
        )
        return [(printing_id, score * config.SLEEVE_TITLE_SCORE_FACTOR)
                for printing_id, score in sleeve_matches]

    def identify_split_names(self, card_image):
        split_matches = {}
        single_title_matches = {}
        for rotation in (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE):
            rotated = cv2.rotate(card_image, rotation)
            readings = [read_titles(rotated, region) for region in config.SPLIT_NAME_OCR_REGIONS]
            left, right = [
                dict(self.rank_readings(texts, names))
                for texts, names in zip(readings, self.split_names)
            ]
            for printing_id in left.keys() & right.keys():
                score = min(left[printing_id], right[printing_id])
                split_matches[printing_id] = max(split_matches.get(printing_id, 0), score)
            for index, candidates in enumerate((left, right)):
                other = (right, left)[index]
                wrong_side = dict(self.rank_readings(readings[1 - index], self.split_names[index]))
                for printing_id, score in candidates.items():
                    if (score >= config.SPLIT_SINGLE_TITLE_MIN_SCORE
                            and printing_id not in other and printing_id not in wrong_side):
                        score *= config.SPLIT_SINGLE_TITLE_SCORE_FACTOR
                        single_title_matches[printing_id] = max(
                            single_title_matches.get(printing_id, 0), score
                        )
        results = split_matches or single_title_matches
        return sorted(results.items(), key=lambda item: (-item[1], item[0]))

    def identify_dim_binder_names(self, card_image):
        readings = []
        for region in config.BINDER_DIM_TITLE_REGIONS:
            readings.extend(read_titles(card_image, region, contrast_only=True))
        matches = self.rank_readings(readings, self.names)
        if not matches:
            return []
        name = self.printing_names[matches[0][0]]
        agreeing = 0
        for reading in readings:
            individual = self.rank_readings([reading], self.names)
            if individual and self.printing_names[individual[0][0]] == name:
                agreeing += 1
        if agreeing < 2:
            return []
        return [(card_id, score * config.BINDER_TITLE_SCORE_FACTOR)
                for card_id, score in matches if self.printing_names[card_id] == name]

    def identify_basic_land_type(self, card_image):
        readings = []
        for scale in (1, 3):
            readings.extend(read_titles(
                card_image, config.BASIC_LAND_TYPE_REGION, contrast_only=True, scale=scale
            ))
        votes = {}
        exact_basic = set()
        basic_types = ("plains", "island", "swamp", "mountain", "forest")
        for reading in readings:
            words = normalize_name(reading).split()
            found = set()
            for index in range(len(words) - 2):
                basic, land, subtype = words[index:index + 3]
                if fuzz.ratio(basic, "basic") < 60 or land != "land" or len(subtype) < 5:
                    continue
                candidates = process.extract(subtype, basic_types, scorer=fuzz.ratio, limit=2)
                name, score, _ = candidates[0]
                if score < 70 or score - candidates[1][1] < 15:
                    continue
                found.add(name)
                if basic == "basic" and subtype == name:
                    exact_basic.add(name)
            for subtype in found:
                votes[subtype] = votes.get(subtype, 0) + 1
        if len(votes) != 1:
            return []
        candidates = [name for name, count in votes.items()
                      if count >= 2 and name in exact_basic]
        if len(candidates) != 1:
            return []
        name = candidates[0]
        return [(card_id, 0.80) for card_id in self.names.get(name, [])
                if normalize_name(self.printing_names[card_id]) == name]

    def identify_upside_down(self, card_image):
        """The title read from the other end of the card; only a good reading counts."""
        found = self.rank_readings(read_titles(cv2.rotate(card_image, cv2.ROTATE_180)), self.names)
        return found if found and found[0][1] >= config.UPSIDE_DOWN_MIN_SCORE else []

    def identify_from_rules(self, card_image):
        readings = read_rules(card_image)
        verbs = {
            "deal", "deals", "enters", "gets", "gains", "has", "is", "attacks",
            "becomes", "leaves", "dies", "can", "may", "must",
        }
        found = {}
        for reading in readings:
            words = normalize_name(reading).split()
            aliases = set()
            for end in range(1, len(words)):
                if words[end] not in verbs:
                    continue
                for start in range(max(0, end - 12), end):
                    alias = " ".join(words[start:end])
                    if len(alias.replace(" ", "")) >= 5 and alias in self.names:
                        aliases.add(alias)
            for alias in aliases:
                found[alias] = found.get(alias, 0) + 1
        agreed = [alias for alias, count in found.items() if count >= 2]
        if len(agreed) != 1:
            return []
        print("Title unreadable; suggesting a name found in the rules text. Confirm carefully.", flush=True)
        return [(printing_id, 0.70) for printing_id in self.names[agreed[0]]]

    def identify(self, card_image, alternate_card_image=None, trace=None):
        """trace: optional dict that receives how the card was identified (for improvement data)."""
        trace = {} if trace is None else trace
        matches = self.identify_names(card_image)
        trace["method"] = getattr(self, "names_method", "title") if matches else None
        # Only a title actually read from the card can be confirmed by its artwork;
        # the fallbacks below always need the user's confirmation.
        title_read = bool(matches)
        if (alternate_card_image is not None
                and (not matches or matches[0][1] < config.BINDER_WEAK_TITLE_THRESHOLD)):
            dim_matches = self.identify_dim_binder_names(card_image)
            if dim_matches and (not matches or dim_matches[0][1] > matches[0][1]):
                print("Title read using enhanced binder contrast; confirm carefully.", flush=True)
                matches = dim_matches
                title_read = False
                trace["method"] = "binder_contrast"
        if not matches and alternate_card_image is not None:
            matches = self.identify_names(alternate_card_image)
            if matches:
                print("Title read using a wider binder crop; confirm carefully.", flush=True)
                matches = [(card_id, score * config.BINDER_TITLE_SCORE_FACTOR)
                           for card_id, score in matches]
                card_image = alternate_card_image
                trace["method"] = "binder_wide_crop"
        if not matches or matches[0][1] < config.UPSIDE_DOWN_RETRY_THRESHOLD:
            found = self.identify_upside_down(card_image)
            if found and (not matches or found[0][1] > matches[0][1]):
                matches, card_image, title_read = found, cv2.rotate(card_image, cv2.ROTATE_180), True
                trace["method"] = "upside_down"
        if not matches or matches[0][1] < config.BASIC_LAND_RETRY_THRESHOLD:
            land_matches = self.identify_basic_land_type(card_image)
            if land_matches:
                print("Title read from basic land type line; confirm carefully.", flush=True)
                matches = land_matches
                title_read = False
                trace["method"] = "land_type_line"
        if not matches:
            matches = self.identify_from_rules(card_image)
            if matches:
                trace["method"] = "rules_text"
        return rank_printings(card_image, matches, self.database_path,
                              art_confirmation=title_read, trace=trace)

    def summarize(self, matches, limit=3):
        """Group printings by card name for display; no printing is selected."""
        groups = {}
        for printing_id, score in matches:
            name = self.printing_names[printing_id]
            if name not in groups:
                groups[name] = [score, 0]
            groups[name][1] += 1
        return [(name, *values) for name, values in list(groups.items())[:limit]]


_identifier = None


def get_identifier():
    global _identifier
    if _identifier is None:
        _identifier = MagicIdentifier(config.DATABASE_PATH)
    return _identifier


def identify(card_image, alternate_card_image=None, trace=None):
    return get_identifier().identify(card_image, alternate_card_image, trace)
