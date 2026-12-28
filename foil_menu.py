"""G: choose the foil type that every new scan is recorded as."""

import cv2
import numpy as np

from finishes import ordered_finishes
from ui_text import draw_text, fit_text

PER_PAGE = 9


def choose_foil_mode(window, current, counts=None, game="magic"):
    """Show the finish list, special foils by printing count; return the chosen code or None."""
    finishes = ordered_finishes(counts or {}, game)
    pages = (len(finishes) + PER_PAGE - 1) // PER_PAGE
    codes = [code for code, _ in finishes]
    page = codes.index(current) // PER_PAGE if current in codes else 0
    while True:
        entries = finishes[page * PER_PAGE:(page + 1) * PER_PAGE]
        canvas = np.full((470, 800, 3), (35, 29, 24), dtype=np.uint8)
        labels = [
            ("Foil type for new scans", (20, 15), 30, (255, 255, 255), 0),
            (f"Page {page + 1}/{pages}", (640, 25), 18, (200, 200, 200), 0),
        ]
        for row, (code, name) in enumerate(entries):
            marker = "  <- current" if code == current else ""
            color = (0, 255, 0) if code == current else (255, 255, 255)
            labels.append((fit_text(f"{row + 1}: {name}{marker}", 22, 760),
                           (30, 70 + row * 36), 22, color, 0))
        labels.append(("1-9: choose | 0: non-foil (mode off) | P/N: pages | Esc: back",
                       (20, 410), 18, (225, 225, 225), 0))
        cv2.imshow(window, draw_text(canvas, labels))
        key = cv2.waitKey(50) & 0xFF
        if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1 or key == 27:
            return None
        if key == ord("0"):
            return "nonfoil"
        if ord("1") <= key <= ord("9") and key - ord("1") < len(entries):
            return entries[key - ord("1")][0]
        if key in (ord("n"), ord("N")):
            page = min(pages - 1, page + 1)
        elif key in (ord("p"), ord("P")):
            page = max(0, page - 1)
