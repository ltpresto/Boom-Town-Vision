"""Card conditions, named as in Card Inventory, and which one new scans get.

The setting is one condition for every card, or ASK: a question after each scan.
"""

import cv2
import numpy as np

from ui_text import draw_text, fit_text

CONDITIONS = (
    ("near_mint", "Near Mint", "NM"),
    ("lightly_played", "Lightly Played", "LP"),
    ("moderately_played", "Moderately Played", "MP"),
    ("heavily_played", "Heavily Played", "HP"),
    ("damaged", "Damaged", "DMG"),
)
CODES = tuple(code for code, _, _ in CONDITIONS)
DEFAULT = "near_mint"
ASK = "ask"  # as a setting: ask for each card; in the scan history: not answered yet
ASK_LABEL = "Ask for each card"


def label(code):
    return next((name for known, name, _ in CONDITIONS if known == code), "")


def short(code):
    return next((letters for known, _, letters in CONDITIONS if known == code), "")


def from_key(key):
    """The condition for the keys 1 to 5, or None."""
    index = key - ord("1")
    return CODES[index] if 0 <= index < len(CODES) else None


def saved(connection):
    row = connection.execute("SELECT value FROM app_settings WHERE key='condition'").fetchone()
    return row[0] if row and row[0] in (*CODES, ASK) else DEFAULT


def save(connection, setting):
    if setting not in (*CODES, ASK):
        raise ValueError(f"Unknown condition: {setting}")
    with connection:
        connection.execute(
            "INSERT INTO app_settings (key, value) VALUES ('condition', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (setting,))


def summary(counts):
    """'3 NM, 1 LP' from {condition code: copies}, best first. Copies scanned without a condition are left out."""
    return ", ".join(f"{counts[code]} {short(code)}" for code in CODES if counts.get(code))


def choose(window, current, last_card=None):
    """C: the condition for new scans. Returns a setting, 'last' to change the last scanned card, or None."""
    while True:
        canvas = np.full((400, 800, 3), (35, 29, 24), dtype=np.uint8)
        labels = [("Condition", (20, 15), 30, (255, 255, 255), 0)]
        for row, (code, text) in enumerate(((ASK, ASK_LABEL), *((c, f"Every card is {name}") for c, name, _ in CONDITIONS))):
            chosen = code == current
            labels.append((f"{row}: {text}{'  <- current' if chosen else ''}", (30, 70 + row * 36), 22,
                           (0, 255, 0) if chosen else (255, 255, 255), 0))
        if last_card:
            labels.append((fit_text(f"L: change the last card ({last_card})", 20, 760), (30, 298), 20, (225, 225, 225), 0))
        labels.append(("0-5: choose | Esc: back", (20, 350), 18, (225, 225, 225), 0))
        cv2.imshow(window, draw_text(canvas, labels))
        key = cv2.waitKey(50) & 0xFF
        if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1 or key in (27, ord("c"), ord("C")):
            return None
        if key == ord("0"):
            return ASK
        if from_key(key):
            return from_key(key)
        if last_card and key in (ord("l"), ord("L")):
            return "last"


def draw_question(display, card_name):
    """Darken the left of the picture for the pop-up; returns its labels."""
    top, bottom, right = 92, 92 + 46 + 34 * len(CONDITIONS) + 36, 350
    display[top:bottom, 12:right] = display[top:bottom, 12:right] // 6
    cv2.rectangle(display, (12, top), (right, bottom), (240, 240, 240), 1)
    labels = [(fit_text(f"Condition: {card_name}", 20, right - 34), (24, top + 10), 20, (80, 215, 255), 0)]
    labels += [(f"{index + 1}: {name}", (30, top + 46 + index * 34), 22, (255, 255, 255), 0)
               for index, (_, name, _) in enumerate(CONDITIONS)]
    labels.append(("U: undo this card", (30, bottom - 30), 18, (210, 210, 210), 0))
    return labels
