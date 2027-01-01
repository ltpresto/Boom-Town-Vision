"""Paginated collection and scan-history views for the scanner window."""

from datetime import datetime

import cv2
import numpy as np

import conditions
import games
from collection import collection_rows, scan_history_rows
from finishes import label as finish_label
from ui_text import draw_text, fit_text


PAGE_SIZE = 7


def local_time(value):
    """A stored moment (UTC) as this computer's clock shows it."""
    return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %I:%M %p")


class CollectionMenu:
    def __init__(self, connection):
        self.connection = connection
        self.view = "collection"
        self.page = 0
        self.total = 0
        self.cards = 0
        self.pages = 1
        self.rows = []

    def refresh(self):
        table = "collection" if self.view == "collection" else "scan_history"
        self.total = self.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        self.cards = self.connection.execute(
            "SELECT COALESCE(SUM(quantity), 0) FROM collection").fetchone()[0]
        self.pages = max(1, (self.total + PAGE_SIZE - 1) // PAGE_SIZE)
        self.page = min(self.page, self.pages - 1)
        offset = self.page * PAGE_SIZE
        if self.view == "collection":
            self.rows = collection_rows(self.connection, PAGE_SIZE, offset)
        else:
            self.rows = scan_history_rows(self.connection, PAGE_SIZE, offset)

    def switch(self, view):
        if view not in ("collection", "history"):
            raise ValueError(f"Unknown menu view: {view}")
        self.view = view
        self.page = 0
        self.refresh()

    def move(self, delta):
        self.page = max(0, min(self.pages - 1, self.page + delta))
        self.refresh()

    def draw(self):
        width, height = 800, 600
        canvas = np.full((height, width, 3), (35, 29, 24), dtype=np.uint8)
        title = "Collection" if self.view == "collection" else "Scan History"
        labels = [
            (title, (20, 10), 30, (255, 255, 255), 0),
            ("C: Collection | H: History | P/N: Previous/Next | M/Esc: Back | Q: Quit",
             (20, 52), 18, (225, 225, 225), 0),
            (f"Page {self.page + 1} of {self.pages}   |   {self.total} entries"
             + (f"   |   {self.cards} cards" if self.view == "collection" else ""),
             (20, 80), 18, (200, 200, 200), 0),
        ]
        if not self.rows:
            empty = "Your collection is empty." if self.view == "collection" else "No recorded scans yet."
            labels.append((empty, (20, 120), 22, (255, 255, 255), 0))
        for index, row in enumerate(self.rows):
            y = 110 + index * 62
            game, _, name, code, set_name, number, finish, value = row[:8]
            labels.append((fit_text(name, 22, 750), (20, y), 22, (255, 255, 255), 0))
            if self.view == "collection":
                description = f"{set_name} ({code.upper()} #{number})  |  {finish_label(finish)}  |  Quantity: {value}" + (f" ({row[10]})" if row[10] else "")
            else:
                status = "UNDONE" if row[8] else "added"
                description = (f"{local_time(value)}  |  {code.upper()} #{number}  |  {finish_label(finish)}  |  "
                               + (f"{conditions.short(row[9])}  |  " if conditions.short(row[9]) else "") + status)
            if game != "magic":
                description = f"{games.label(game)}  |  {description}"
            labels.append((fit_text(description, 18, 750), (20, y + 26), 18, (200, 200, 200), 0))
        if self.view == "history":
            labels.append(
                ("History starts with scans made after this feature was added.",
                 (20, 565), 17, (200, 200, 200), 0)
            )
        return draw_text(canvas, labels)


def show_menu(menu, window):
    menu.refresh()
    display = menu.draw()
    while True:
        cv2.imshow(window, display)
        key = cv2.waitKey(50) & 0xFF
        if key in (ord("m"), ord("M"), 27):
            return False
        if key in (ord("q"), ord("Q")) or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
            return True
        if key in (ord("c"), ord("C")):
            menu.switch("collection")
        elif key in (ord("h"), ord("H")):
            menu.switch("history")
        elif key in (ord("n"), ord("N")):
            menu.move(1)
        elif key in (ord("p"), ord("P")):
            menu.move(-1)
        else:
            continue
        display = menu.draw()
