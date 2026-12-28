"""Riftbound card recognition: the same rules and limits as the phone scanner (riftbound.js, vision.js).

The printed set and number ("UNL 131/219") name the card; its picture must agree before it is added.
riftbound.json lists every card with what its picture looks like, so nothing is downloaded to recognise one.
Only the pictures shown when asking come from Riot.
"""

import base64
import json
import re

import cv2
import numpy as np
import pytesseract
from rapidfuzz import fuzz, process

import config
from detection import flatten_card, order_corners
from magic_identifier import normalize_name, tesseract_path
from printing_identifier import ocr_all

# Picture distance: differing bits of two 64-bit hashes, 0 to 128. Colour agreement: 0 to 1.
SURE, SUGGEST, NEAR, MIN_COLOR, GAP = 16, 24, 34, 0.60, 14
NAME_MIN, CERTAIN, ASK = 0.80, 0.97, 0.85

ART_REGION = (0.06, 0.10, 0.94, 0.54)
CODE_REGION = (0.03, 0.94, 0.52, 0.995)
NAME_REGION = (0.07, 0.54, 0.93, 0.82)
WIDE_CODE_REGION = (0.02, 0.91, 0.46, 0.99)
WIDE_NAME_REGION = (0.05, 0.60, 0.75, 0.80)
MIN_OUTLINE_AREA = 0.06

FINISHES = {"n": ["nonfoil"], "f": ["foil"], "nf": ["nonfoil", "foil"]}
IMAGES = "https://cmsassets.rgpub.io/sanity/images/dsfx7636/"


def image_url(path, width=300):
    return f"{IMAGES}{path}{'&' if '?' in path else '?'}w={width}&h={width * 2}&fit=max&fm=jpg&q=80"


# ------------------------------------------------------------------ what a picture looks like

_COS = np.cos(np.pi * np.arange(8)[:, None] * (2 * np.arange(32)[None, :] + 1) / 64)


def picture_hash(image):
    small = cv2.resize(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (32, 32), interpolation=cv2.INTER_AREA)
    values = (_COS @ small.astype(np.float64) @ _COS.T).ravel()
    return values > np.median(values)


def picture_colors(image):
    small = cv2.resize(image, (8, 8), interpolation=cv2.INTER_AREA)[:, :, ::-1].astype(np.float64).reshape(-1, 3)
    return ((small - small.mean(axis=0)) / np.maximum(small.std(axis=0), 1)).ravel()


def crop(image, region):
    height, width = image.shape[:2]
    left, top, right, bottom = region
    return image[int(top * height):int(bottom * height), int(left * width):int(right * width)]


def features(card):
    """(hash of the whole card followed by the hash of its upper part, colours)"""
    return np.concatenate((picture_hash(card), picture_hash(crop(card, ART_REGION)))), picture_colors(card)


def colors_agree(first, second):
    norm = float(np.linalg.norm(first) * np.linalg.norm(second))
    return min(1.0, max(0.0, float(first @ second) / norm)) if norm else 0.0


def characters_apart(first, second):
    """How many characters differ between two codes, e.g. RAD-R01 and VEN-R01: 3."""
    row = list(range(len(second) + 1))
    for i, a in enumerate(first, 1):
        following = [i]
        for j, b in enumerate(second, 1):
            following.append(min(row[j] + 1, following[j - 1] + 1, row[j - 1] + (a != b)))
        row = following
    return row[-1]


# ------------------------------------------------------------------ the card list and the decision

_CODE = re.compile(r"([A-Z0-9]{3})[^A-Z0-9]{1,6}((?:R|SP|T)?[0-9OILS]{1,3})([A-Z*\"'°@%]?)\s*"
                   r"(?:[/|]\s*([0-9OILS]{2,3}))?(?![0-9])")
_DIGITS = str.maketrans("OILS", "0115")
_LETTERS = str.maketrans("056", "OSG")


class RiftboundCards:
    def __init__(self, data):
        self.made = data["made"]
        self.cards = []
        self.by_base = {}  # (set, number without its a or *) -> card positions
        self.names = {}  # the name as printed -> full names
        bits, colors = [], []
        for position, (code, name, landscape, finishes, path, whole, art, color) in enumerate(data["cards"]):
            set_code, _, rest = code.partition("-")
            number, _, total = rest.partition("/")
            letters, digits = re.match(r"([A-Z]*)0*(\d+)", number).groups()
            base = (set_code, letters + digits)
            self.cards.append({
                "id": code, "name": name, "set_code": set_code, "set_name": data["sets"][set_code],
                "number": number, "total": int(total) if total else None, "base": base,
                "landscape": bool(landscape), "finishes": FINISHES[finishes], "path": path,
            })
            self.by_base.setdefault(base, []).append(position)
            # A unit shows "Ahri" over "Alluring", a legend only "Loose Cannon".
            for part in (name, *name.split(", ")):
                self.names.setdefault(normalize_name(part), set()).add(name)
            bits.append(np.unpackbits(np.frombuffer(bytes.fromhex(whole + art), dtype=np.uint8)))
            colors.append((np.frombuffer(base64.b64decode(color), dtype=np.uint8).astype(np.float64) - 128) / 30)
        self.position = {card["id"]: index for index, card in enumerate(self.cards)}
        self.bits, self.colors = np.array(bits, dtype=bool), np.array(colors)
        self.sets = {card["set_code"] for card in self.cards}

    def codes(self, readings):
        """Every card the small print can mean. Without a readable suffix that is each version of the number."""
        found = set()
        for reading in readings:
            for match in _CODE.finditer(reading.upper().replace("\n", " ")):
                set_code = match[1].translate(_LETTERS)
                if set_code not in self.sets:
                    continue
                letters, number = re.match(r"(R|SP|T)?(.*)$", match[2]).groups()
                base = (letters or "") + str(int(number.translate(_DIGITS)))
                total = int(match[4].translate(_DIGITS)) if match[4] else None
                # Half a number, or one with another set's total, is not enough.
                found.update(position for position in self.by_base.get((set_code, base), ())
                             if self.cards[position]["total"] == total
                             or (total is not None and self.cards[position]["total"] is None))
        return found

    def look(self, views):
        """[(card position, view, distance, colour agreement)], most alike first.
        views: the features the right way up and upside down."""
        distances = np.array([(self.bits != bits).sum(axis=1) for bits, _ in views])
        turns, nearest = distances.argmin(axis=0), distances.min(axis=0)
        return [(int(i), int(turns[i]), int(nearest[i]), colors_agree(views[turns[i]][1], self.colors[i]))
                for i in np.argsort(nearest, kind="stable")[:30]]

    def twins(self, position):
        """Other cards with the same picture: signed cards and runes printed again."""
        apart = (self.bits != self.bits[position]).sum(axis=1)
        return [int(i) for i in np.flatnonzero(apart < GAP) if i != position]

    def rank_names(self, readings):
        """The full names whose printed form was read."""
        found = set()
        for line in (line for reading in readings for line in reading.split("\n")):
            query = normalize_name(line)
            if len(query.replace(" ", "")) < config.NAME_MATCH_MIN_LENGTH:
                continue
            for alias, _, _ in process.extract(query, self.names.keys(), scorer=fuzz.ratio,
                                               score_cutoff=NAME_MIN * 100, limit=5):
                found |= self.names[alias]
        return found

    def decide(self, looks, codes, names):
        """(certain, [(card id, score)]). Certain only when the picture clearly shows one card and the printed
        number, or else the name, says the same. Anything that disagrees or looks alike is asked."""
        best, _, distance, agreement = looks[0]
        alike = [position for position, _, other, _ in looks if other < distance + GAP]
        seen = distance <= NEAR and agreement >= MIN_COLOR
        twins = self.twins(best)
        group = [best, *twins]
        # The picture alone leaves no doubt. Needed when no number could be read.
        clear = seen and all(position in group for position in alike)
        read = sorted(codes)
        agreed = [position for position in group if position in codes]
        certain = None
        if seen and len(agreed) == 1:
            card = agreed[0]
            versions = self.by_base[self.cards[card]["base"]]
            # Another version with the same number must look clearly different. Where only the number tells cards
            # apart, one misread character must not be able to turn it into another.
            if (all(position == card or position not in versions for position in alike)
                    and all(other == card or characters_apart(self.cards[card]["id"], self.cards[other]["id"]) >= 2
                            for other in group)):
                certain = card
        elif clear and not twins and not read and self.cards[best]["name"] in names:
            certain = best
        scores = {}

        def add(positions, score):
            for position in positions:
                if position not in scores:
                    scores[position] = score - len(scores) * 0.001

        if certain is not None:
            add([certain], CERTAIN)
        if certain is not None or clear:
            add([*agreed, *group], ASK if certain is None else 0.5)
        add(read, 0.7)
        # Glare can spoil the colours of a picture that otherwise matches well: good enough to suggest, not to add.
        if seen or distance <= SUGGEST:
            add(alike[:6], 0.6)
        # Without a picture or a number, a name alone is only a suggestion.
        if not scores:
            add([i for i, card in enumerate(self.cards) if card["name"] in names][:12], 0.5)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:12]
        return certain is not None, [(self.cards[position]["id"], score) for position, score in ranked]


# ------------------------------------------------------------------ one scan

def possible_cards(frame):
    """Every outline in the frame that could be a card, largest first."""
    scale = min(1, 900 / max(frame.shape[:2]))
    small = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    height, width = small.shape[:2]
    found = []
    for plane in (cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), small[:, :, 2], small[:, :, 0]):
        for blur in (5, 11):
            smooth = cv2.GaussianBlur(plane, (blur, blur), 0)
            for low, high in ((50, 150), (20, 60)):
                edges = cv2.morphologyEx(cv2.Canny(smooth, low, high), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
                for contour in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
                    hull = cv2.convexHull(contour)
                    area = cv2.contourArea(hull)
                    if not MIN_OUTLINE_AREA * width * height <= area <= 0.985 * width * height:
                        continue
                    for loose in (0.02, 0.04, 0.07):
                        polygon = cv2.approxPolyDP(hull, loose * cv2.arcLength(hull, True), True)
                        if len(polygon) <= 4:
                            break
                    if len(polygon) != 4:
                        continue
                    corners = order_corners(polygon)
                    sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
                    across, down = sides[0] + sides[2], sides[1] + sides[3]
                    if abs(min(across, down) / max(across, down) - config.CARD_ASPECT_RATIO) > config.ASPECT_TOLERANCE:
                        continue
                    size = np.array([width, height])
                    if all(np.linalg.norm((corners - other) / size, axis=1).max() >= 0.006 for _, other in found):
                        found.append((area, corners))
    found.sort(key=lambda item: -item[0])
    return [corners / np.float32(scale) for _, corners in found[:12]]


def _look(cards, frame, corners):
    card = flatten_card(frame, corners)
    return corners, cards.look([features(card), features(cv2.rotate(card, cv2.ROTATE_180))])


def best_outline(cards, frame, corners):
    """The outline whose contents look most like a real card. The usual one is kept when it already does."""
    best = _look(cards, frame, corners)
    if best[1][0][2] > SURE:
        for other in possible_cards(frame):
            tried = _look(cards, frame, other)
            if tried[1][0][2] < best[1][0][2]:
                best = tried
            if best[1][0][2] <= SURE:
                break
    return best


def find_card(frame, centered=False):
    """Corners of a Riftbound card that the usual detection missed (many have no border), or None.
    Only an outline whose contents resemble a card on the list counts, so the background never triggers a scan."""
    cards = get_cards()
    middle = (frame.shape[1] / 2, frame.shape[0] / 2)
    best = None
    for corners in possible_cards(frame):
        if centered and cv2.pointPolygonTest(corners, middle, False) < 0:
            continue
        distance = _look(cards, frame, corners)[1][0][2]
        if distance <= SUGGEST and (best is None or distance < best[0]):
            best = (distance, corners)
            if distance <= SURE:
                break
    return None if best is None else best[1]


def _read(card, region, scale, sharpen):
    gray = cv2.cvtColor(crop(card, region), cv2.COLOR_BGR2GRAY)
    if scale != 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    middle = (cv2.addWeighted(gray, 2, cv2.GaussianBlur(gray, (0, 0), 1), -1, 0) if sharpen else
              cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1])
    contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    try:
        return ocr_all((gray, middle, contrast), "--psm 6")
    except (pytesseract.TesseractError, pytesseract.TesseractNotFoundError) as error:
        raise RuntimeError(f"Riftbound text OCR failed: {error}") from error


def _upright(card, wide, turn):
    """The card as it is read. wide: a Battlefield, printed sideways. turn: it is upside down."""
    if wide:
        return cv2.rotate(card, cv2.ROTATE_90_COUNTERCLOCKWISE if turn else cv2.ROTATE_90_CLOCKWISE)
    return cv2.rotate(card, cv2.ROTATE_180) if turn else card


def identify(frame, corners, trace=None):
    """[(card id, score)], best first. trace: optional dict that receives how the card was identified."""
    cards = get_cards()
    corners, looks = best_outline(cards, frame, corners)
    best, turn, distance, _ = looks[0]
    # The print is smaller than on Magic cards, so it is read from a larger copy.
    large = flatten_card(frame, corners, scale=2)
    # The picture tells which way up the card is. When it doesn't, try each way until a number can be read.
    ways = [(cards.cards[best]["landscape"], turn)]
    if distance > NEAR:
        ways += [way for way in ((False, 0), (False, 1), (True, 0), (True, 1)) if way != ways[0]]
    codes, names = set(), set()
    for wide, turned in ways:
        upright = _upright(large, wide, turned)
        codes = cards.codes(_read(upright, WIDE_CODE_REGION if wide else CODE_REGION, 2, False))
        if best not in codes:
            names = cards.rank_names(_read(upright, WIDE_NAME_REGION if wide else NAME_REGION, 1, True))
        if codes:
            break
    certain, matches = cards.decide(looks, codes, names)
    if trace is not None:
        trace["method"] = "riftbound" if matches else None
        trace["collector_match"] = best in codes
        trace["confirmed"] = matches[0][0] if certain else None
        trace["evidence"] = {cards.cards[position]["id"]: (apart, color) for position, _, apart, color in looks}
    return matches


# ------------------------------------------------------------------ loading

_cards = None


def get_cards():
    global _cards
    if _cards is None:
        try:
            _cards = RiftboundCards(json.loads(config.RIFTBOUND_DATA_PATH.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError) as error:
            raise RuntimeError(f"The Riftbound card list could not be loaded: {error}") from error
    return _cards


def prepare(connection):
    """Load the card list and copy it into the reference cards when it is new, so scans can be logged."""
    cards = get_cards()
    version = f"{cards.made} {len(cards.cards)}"
    row = connection.execute("SELECT value FROM app_settings WHERE key='riftbound_data_version'").fetchone()
    if row and row[0] == version:
        return
    with connection:
        # The scryfall_id column holds the card's own id in every game; for Riftbound that is its printed code.
        connection.executemany(
            "INSERT INTO reference_cards (scryfall_id, game, name, set_code, set_name, collector_number, lang, "
            "finishes, frame_effects, promo, layout, normal_image_url, image_uris, card_faces) "
            "VALUES (?, 'riftbound', ?, ?, ?, ?, 'en', ?, '[]', 0, ?, ?, '{}', '[]') "
            "ON CONFLICT(scryfall_id) DO UPDATE SET name=excluded.name, set_code=excluded.set_code, "
            "set_name=excluded.set_name, collector_number=excluded.collector_number, finishes=excluded.finishes, "
            "layout=excluded.layout, normal_image_url=excluded.normal_image_url",
            [(card["id"], card["name"], card["set_code"].lower(), card["set_name"], card["number"],
              json.dumps(card["finishes"]), "landscape" if card["landscape"] else "portrait", image_url(card["path"]))
             for card in cards.cards],
        )
        connection.execute(
            "INSERT INTO app_settings (key, value) VALUES ('riftbound_data_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (version,))
