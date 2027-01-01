"""Handle confirmation, collection updates, and undo for the camera UI."""

import math
import time

import conditions
import config
import feedback
import inventory_sync
from finishes import label as finish_label, next_finish, printing_finishes
from database import (
    add_scan, change_scan_finish, scan_condition, set_scan_condition, unanswered_scan, undo_scan,
)
from printing_identifier import reference_details_from_connection


PRINTINGS_PER_PAGE = 3


def short_name(card):
    return card["name"] if len(card["name"]) <= 36 else card["name"][:33] + "..."  # keeps the rest in view


def described(card, finish, condition):
    """'Opt DMR #60 (Foil, LP)'"""
    extra = ", ".join(filter(None, (finish_label(finish), conditions.short(condition))))
    return f"{short_name(card)} {card['set_code'].upper()} #{card['collector_number']} ({extra})"


class ScanWorkflow:
    def __init__(self, connection):
        self.connection = connection
        self.game = "magic"  # chosen with R
        self.foil_mode = "nonfoil"  # chosen with G; every new scan starts with it
        self.finish = self.foil_mode
        self.condition = conditions.saved(connection)  # chosen with C: one for every card, or conditions.ASK
        self.asking = False  # the condition of the last scan is being asked
        self.pending = []
        self.printings = []
        self.printings_page = 0
        self.browsing_printings = False
        self.details = {}
        self.history = []
        self.hold_scan = None
        self.status = "Show a card to the camera"
        self.flash_until = 0.0
        self.feedback_id = None  # improvement-data report of the latest scan, if sharing
        self.feedback_by_history = {}

    def attach_feedback(self, report_id, auto_added):
        """Link the latest scan's report so the user's next actions are added to it."""
        self.feedback_id = report_id
        if report_id is not None and auto_added and self.history:
            self.feedback_by_history[self.history[-1][0].history_id] = report_id

    @property
    def busy(self):
        """Whether a question is open; nothing is scanned meanwhile."""
        return bool(self.pending) or self.asking

    def set_condition(self, setting):
        """C: the condition of every new scan, or conditions.ASK. Remembered."""
        conditions.save(self.connection, setting)
        self.condition = setting
        self.status = ("Condition: asked for each card" if setting == conditions.ASK
                       else f"Condition: every card is {conditions.label(setting)}")
        print(self.status, flush=True)

    def _ask_condition(self):
        self.asking = True
        self.status = f"Added: {short_name(self.history[-1][1])} - choose its condition, 1 to {len(conditions.CODES)}"

    def ask_last_again(self):
        """Ask the last scan's condition once more, to change it."""
        if not self.history:
            return
        scan = self.history[-1][0]
        if inventory_sync.hold(self.connection, scan.history_id) not in (None, "pending"):
            self.status = "That card was already sent to inventory; change its condition there"
            return
        set_scan_condition(self.connection, scan, conditions.ASK)
        self._ask_condition()

    def resume_question(self):
        """Ask again for the scan whose question was open when the scanner closed."""
        scan = unanswered_scan(self.connection, conditions.ASK)
        if scan is None:
            return
        card = reference_details_from_connection(self.connection, [scan.scryfall_id]).get(scan.scryfall_id)
        if card is None:
            return
        self.history.append((scan, card))
        self._ask_condition()

    def answer_condition(self, code):
        scan, card = self.history[-1]
        self.asking = False
        set_scan_condition(self.connection, scan, code)
        self.status = f"Added: {described(card, scan.finish, code)}"
        if inventory_sync.set_condition(self.connection, scan.history_id, code) not in (None, "pending"):
            self.status = f"{conditions.label(code)} saved here - already sent to inventory; change it there"
        self.flash_until = time.monotonic() + config.CONFIRMATION_FLASH_SECONDS
        print(self.status, flush=True)

    def start_hold(self):
        self.hold_scan = None
        self.flash_until = 0.0

    def release_hold(self):
        self.hold_scan = None
        self.flash_until = 0.0
        if not self.pending:
            self.finish = self.foil_mode

    def process(self, matches, details):
        if self.busy:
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
            "WHERE game=? AND lang='en' AND name=? "
            "ORDER BY set_name COLLATE NOCASE, collector_number, scryfall_id",
            (self.game, name),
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
        numbers = "1" if len(self.pending) == 1 else f"1-{len(self.pending)}"
        if self.printings:
            self.status = f"Needs confirmation: choose {numbers}, press 4 for all printings, or skip"
        else:
            self.status = f"Needs confirmation: choose {numbers} or skip"

    def _clear_confirmation(self):
        self.pending = []
        self.printings = []
        self.printings_page = 0
        self.browsing_printings = False

    def _log(self, card_id, hold_present, sent_candidates=None, condition=None):
        condition = condition or self.condition
        ask = condition == conditions.ASK
        self.finish = self._real_finish(card_id)
        scan = add_scan(self.connection, card_id, self.finish, self.game, condition)
        self.history.append((scan, self.details[card_id]))
        # A card the user picked is certain; send it alone at full score.
        inventory_sync.enqueue(self.connection, scan, sent_candidates or [(card_id, 1.0)],
                               condition=None if ask else condition, held=ask)
        self.hold_scan = scan if hold_present else None
        self._clear_confirmation()
        card = self.details[card_id]
        self.status = f"Added: {described(card, self.finish, '' if ask else condition)}"
        self.flash_until = time.monotonic() + config.CONFIRMATION_FLASH_SECONDS
        print(self.status, flush=True)
        if ask:
            self._ask_condition()
        if not hold_present:
            self.finish = self.foil_mode

    def select(self, index, hold_present):
        candidates = self.displayed_candidates
        if not candidates or index >= len(candidates) or index < 0:
            self.status = "No candidate at that number"
            return
        source = "all_printings" if self.browsing_printings else "suggestions"
        card_id = candidates[index][0]
        self._log(card_id, hold_present)
        if self.feedback_id is not None:
            feedback.update(self.connection, self.feedback_id, outcome="picked",
                            picked_scryfall_id=card_id, picked_rank=index + 1,
                            picked_from=source, finish=self.history[-1][0].finish)
            self.feedback_by_history[self.history[-1][0].history_id] = self.feedback_id

    def skip(self, hold_present=False):
        if self.pending:
            self._clear_confirmation()
            self.status = "Skipped - nothing added"
            self.flash_until = 0.0
            feedback.update(self.connection, self.feedback_id, outcome="skipped")
            if not hold_present:
                self.finish = self.foil_mode
            print(self.status, flush=True)
        else:
            self.status = "Nothing to skip"

    def set_game(self, game):
        """R: the game every new scan is read as. The special foils belong to Magic."""
        self.game = game
        if game == "riftbound" and self.foil_mode not in ("nonfoil", "foil"):
            self.foil_mode = "nonfoil"
        self.release_hold()
        self.finish = self.foil_mode

    def set_foil_mode(self, finish):
        """G: use this finish for every new scan until another is chosen."""
        self.foil_mode = finish
        self.finish = finish
        self.status = ("Foil mode off - scans are non-foil" if finish == "nonfoil"
                       else f"Foil mode: every scan is {finish_label(finish)}")
        print(self.status, flush=True)

    def _real_finish(self, card_id):
        """The finish to record. Riftbound: always one the card comes in. Magic: a printing that isn't made in
        non-foil is recorded as its first foil; a foil type that was chosen is kept."""
        row = self.connection.execute(
            "SELECT finishes, promo_types FROM reference_cards WHERE scryfall_id=?", (card_id,)).fetchone()
        made = printing_finishes(*row) if row else []
        if made and self.finish not in made and (self.game == "riftbound" or self.finish == "nonfoil"):
            return made[0]
        return self.finish

    def finish_options(self, card_id):
        """Finishes this printing comes in; plain foil/non-foil when the data has fewer than two."""
        row = self.connection.execute(
            "SELECT finishes, promo_types FROM reference_cards WHERE scryfall_id=?", (card_id,)
        ).fetchone()
        options = printing_finishes(*row) if row else []
        if len(options) < 2 and not (options and self.game == "riftbound"):
            options = list(dict.fromkeys(["nonfoil", "foil", *options]))
        return options

    def toggle_finish(self, hold_present):
        """F: next finish. For the card still in view, only finishes its printing comes in."""
        if hold_present and self.hold_scan is not None and self.history:
            scan, card = self.history[-1]
            if scan == self.hold_scan:
                new_finish = next_finish(self.finish_options(scan.scryfall_id), scan.finish)
                if new_finish == scan.finish:
                    self.status = f"This card only comes as {finish_label(new_finish).lower()}"
                    return
                updated = change_scan_finish(self.connection, scan, new_finish)
                self.history[-1] = (updated, card)
                self.hold_scan = updated
                self.status = f"Last scan changed to {finish_label(new_finish)}"
                feedback.update(self.connection,
                                self.feedback_by_history.get(updated.history_id), finish=new_finish)
                if inventory_sync.change_finish(self.connection, updated.history_id, new_finish) not in (None, "pending"):
                    self.status += " - already sent to inventory; fix it there"
                print(self.status, flush=True)
                self.finish = new_finish
                return
        options = list(dict.fromkeys([self.foil_mode, "nonfoil", "foil"]))
        self.finish = next_finish(options, self.finish)

    def add_copy(self):
        """A: the same card once more, for a playset, with the finish of the last scan. Undo takes it back."""
        if self.busy:
            self.status = "Answer the open question first"
            return False
        if not self.history:
            self.status = "Scan a card first, then A adds one more copy of it"
            return False
        last, card = self.history[-1]
        if last.game != self.game:
            self.status = "The last scan was from the other game"
            return False
        waiting, self.finish = self.finish, last.finish
        self.details[last.scryfall_id] = card
        # The next copy can be in another shape: it is asked too when every card is.
        before = scan_condition(self.connection, last)
        same = before if before in conditions.CODES else None
        self._log(last.scryfall_id, hold_present=True,
                  condition=None if self.condition == conditions.ASK else same)
        copies = 0
        for scan, _ in reversed(self.history):
            if (scan.scryfall_id, scan.finish) != (last.scryfall_id, last.finish):
                break
            copies += 1
        if not self.asking:
            self.status += f" - {copies} in a row"
        self.finish = waiting
        return True

    def undo(self):
        if not self.history:
            self.status = "Nothing to undo"
            return
        scan, card = self.history[-1]
        try:
            undo_scan(self.connection, scan)
        except RuntimeError as error:  # changed from outside, e.g. by a second scanner window
            self.status = str(error)
            print(self.status, flush=True)
            return
        self.history.pop()
        self.asking = False
        if self.hold_scan == scan:
            self.hold_scan = None
        self.status = f"Undone: {card['name']} ({finish_label(scan.finish)})"
        feedback.update(self.connection, self.feedback_by_history.pop(scan.history_id, None),
                        undone=True)
        if inventory_sync.cancel(self.connection, scan.history_id) in ("sending", "sent"):
            self.status += " - already sent to inventory; remove it there"
        self.flash_until = 0.0
        print(self.status, flush=True)
