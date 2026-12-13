"""Handle confirmation, collection updates, and undo for the camera UI."""

import math
import time

import config
import inventory_sync
from database import add_scan, change_scan_finish, undo_scan
from printing_identifier import reference_details_from_connection


PRINTINGS_PER_PAGE = 3


class ScanWorkflow:
    def __init__(self, connection):
        self.connection = connection
        self.finish = "nonfoil"
        self.pending = []
        self.printings = []
        self.printings_page = 0
        self.browsing_printings = False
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
        self.details = dict(details)
        top_id, top_score = matches[0]
        margin = top_score - matches[1][1] if len(matches) > 1 else 1.0
        if top_score > config.AUTO_LOG_CONFIDENCE and margin >= config.AUTO_LOG_MIN_MARGIN:
            # The inventory applies its own thresholds to these scores.
            self._log(top_id, hold_present=True, sent_candidates=matches[:3])
        else:
            self.pending = matches[:3]
            self._prepare_printings(matches)
            self._top_candidates_status()
            print("Confirmation needed; no card has been added.", flush=True)

    def _prepare_printings(self, matches):
        name = self.details[self.pending[0][0]]["name"]
        rows = self.connection.execute(
            "SELECT scryfall_id FROM reference_cards "
            "WHERE game='magic' AND lang='en' AND name=? "
            "ORDER BY set_name COLLATE NOCASE, collector_number, scryfall_id",
            (name,),
        ).fetchall()
        ids = [row[0] for row in rows]
        if len(ids) <= PRINTINGS_PER_PAGE:
            return
        available = set(ids)
        ranked = [(card_id, score) for card_id, score in matches if card_id in available]
        ranked_ids = {card_id for card_id, _ in ranked}
        self.printings = ranked + [(card_id, None) for card_id in ids if card_id not in ranked_ids]
        missing = [card_id for card_id in ids if card_id not in self.details]
        self.details.update(reference_details_from_connection(self.connection, missing))

    @property
    def displayed_candidates(self):
        if not self.browsing_printings:
            return self.pending
        start = self.printings_page * PRINTINGS_PER_PAGE
        return self.printings[start:start + PRINTINGS_PER_PAGE]

    def show_printings(self):
        if not self.printings:
            return False
        self.browsing_printings = True
        self.printings_page = 0
        self._printing_status()
        return True

    def move_printings(self, delta):
        pages = (len(self.printings) + PRINTINGS_PER_PAGE - 1) // PRINTINGS_PER_PAGE
        new_page = max(0, min(pages - 1, self.printings_page + delta))
        if new_page == self.printings_page:
            return False
        self.printings_page = new_page
        self._printing_status()
        return True

    def _printing_status(self):
        pages = (len(self.printings) + PRINTINGS_PER_PAGE - 1) // PRINTINGS_PER_PAGE
        name = self.details[self.pending[0][0]]["name"]
        self.status = f"Printings {self.printings_page + 1}/{pages}: {name}"

    def show_top_candidates(self):
        self.browsing_printings = False
        self._top_candidates_status()

    def _top_candidates_status(self):
        if self.printings:
            self.status = "Needs confirmation: choose 1-3, press 4 for all printings, or skip"
        else:
            self.status = "Needs confirmation: choose 1, 2, 3 or skip"

    def _clear_confirmation(self):
        self.pending = []
        self.printings = []
        self.printings_page = 0
        self.browsing_printings = False

    def _log(self, card_id, hold_present, sent_candidates=None):
        scan = add_scan(self.connection, card_id, self.finish)
        self.history.append((scan, self.details[card_id]))
        # A card the user picked is certain; send it alone at full score.
        inventory_sync.enqueue(self.connection, scan, sent_candidates or [(card_id, 1.0)])
        self.hold_scan = scan if hold_present else None
        self._clear_confirmation()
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
        candidates = self.displayed_candidates
        if not candidates or index >= len(candidates) or index < 0:
            self.status = "No candidate at that number"
            return
        self._log(candidates[index][0], hold_present)

    def skip(self, hold_present=False):
        if self.pending:
            self._clear_confirmation()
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
                if inventory_sync.change_finish(self.connection, updated.history_id, new_finish) not in (None, "pending"):
                    self.status += " - already sent to inventory; fix it there"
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
        if inventory_sync.cancel(self.connection, scan.history_id) in ("sending", "sent"):
            self.status += " - already sent to inventory; remove it there"
        self.flash_until = 0.0
        print(self.status, flush=True)
