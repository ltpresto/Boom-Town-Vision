"""Handle confirmation, collection updates, and undo for the camera UI."""

import math
import time

import config
from database import add_scan, change_scan_finish, undo_scan


class ScanWorkflow:
    def __init__(self, connection):
        self.connection = connection
        self.finish = "nonfoil"
        self.pending = []
        self.details = {}
        self.history = []
        self.hold_scan = None
        self.status = "Show a card to the camera"
        self.flash_until = 0.0

    def start_hold(self):
        self.hold_scan = None
        self.flash_until = 0.0

    def release_hold(self):
        self.hold_scan = None
        self.flash_until = 0.0
        if not self.pending:
            self.finish = "nonfoil"

    def process(self, matches, details):
        if self.pending:
            raise RuntimeError("Resolve the current confirmation before scanning another card.")
        if not matches:
            self.status = "No match - remove card and try again"
            print("No match found; nothing was added.", flush=True)
            return
        if any(not math.isfinite(score) or not 0 <= score <= 1 for _, score in matches):
            raise ValueError("Identifier returned an invalid confidence score.")
        self.details = details
        top_id, top_score = matches[0]
        margin = top_score - matches[1][1] if len(matches) > 1 else 1.0
        if top_score > config.AUTO_LOG_CONFIDENCE and margin >= config.AUTO_LOG_MIN_MARGIN:
            self._log(top_id, hold_present=True)
        else:
            self.pending = matches[:3]
            self.status = "Needs confirmation: choose 1, 2, 3 or skip"
            print("Confirmation needed; no card has been added.", flush=True)

    def _log(self, card_id, hold_present):
        scan = add_scan(self.connection, card_id, self.finish)
        self.history.append((scan, self.details[card_id]))
        self.hold_scan = scan if hold_present else None
        self.pending = []
        card = self.details[card_id]
        self.status = (
            f"Added: {card['name']} {card['set_code'].upper()} "
            f"#{card['collector_number']} ({self.finish})"
        )
        self.flash_until = time.monotonic() + config.CONFIRMATION_FLASH_SECONDS
        print(self.status, flush=True)
        if not hold_present:
            self.finish = "nonfoil"

    def select(self, index, hold_present):
        if not self.pending or index >= len(self.pending) or index < 0:
            self.status = "No candidate at that number"
            return
        self._log(self.pending[index][0], hold_present)

    def skip(self, hold_present=False):
        if self.pending:
            self.pending = []
            self.status = "Skipped - nothing added"
            self.flash_until = 0.0
            if not hold_present:
                self.finish = "nonfoil"
            print(self.status, flush=True)
        else:
            self.status = "Nothing to skip"

    def toggle_finish(self, hold_present):
        new_finish = "foil" if self.finish == "nonfoil" else "nonfoil"
        if hold_present and self.hold_scan is not None and self.history:
            scan, card = self.history[-1]
            if scan == self.hold_scan:
                updated = change_scan_finish(self.connection, scan, new_finish)
                self.history[-1] = (updated, card)
                self.hold_scan = updated
                self.status = f"Last scan changed to {new_finish}"
                print(self.status, flush=True)
        self.finish = new_finish

    def undo(self):
        if not self.history:
            self.status = "Nothing to undo"
            return
        scan, card = self.history[-1]
        undo_scan(self.connection, scan)
        self.history.pop()
        if self.hold_scan == scan:
            self.hold_scan = None
        self.status = f"Undone: {card['name']} ({scan.finish})"
        self.flash_until = 0.0
        print(self.status, flush=True)
