import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path

from collection import collection_rows, export_csv
from database import add_scan, change_scan_finish, open_database, undo_scan
from scan_workflow import ScanWorkflow


class CollectionWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.connection = open_database(Path(self.directory.name) / "collection.db")
        self.addCleanup(self.connection.close)
        with self.connection:
            for card_id, name in (("one", "First Card"), ("two", "Second Card")):
                self.connection.execute(
                    "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                    "collector_number, lang, finishes, frame_effects, promo, layout, "
                    "image_uris, card_faces) VALUES (?, ?, 'tst', 'Test Set', '10', "
                    "'en', '[\"nonfoil\", \"foil\"]', '[]', 0, 'normal', '{}', '[]')",
                    (card_id, name),
                )
        self.details = {
            "one": {"name": "First Card", "set_code": "tst", "collector_number": "10"},
            "two": {"name": "Second Card", "set_code": "tst", "collector_number": "10"},
        }

    def entries(self):
        return self.connection.execute(
            "SELECT scryfall_id, finish, quantity FROM collection ORDER BY scryfall_id, finish"
        ).fetchall()

    def test_scanning_increments_and_undo_restores_previous_timestamp(self):
        first = add_scan(self.connection, "one")
        first_date = self.connection.execute(
            "SELECT date_first_added, date_last_scanned FROM collection"
        ).fetchone()
        second = add_scan(self.connection, "one")
        self.assertEqual(self.entries(), [("one", "nonfoil", 2)])
        undo_scan(self.connection, second)
        self.assertEqual(self.entries(), [("one", "nonfoil", 1)])
        self.assertEqual(
            self.connection.execute("SELECT date_first_added, date_last_scanned FROM collection").fetchone(),
            first_date,
        )
        undo_scan(self.connection, first)
        self.assertEqual(self.entries(), [])

    def test_switching_finish_moves_only_the_last_scan_and_can_be_undone(self):
        add_scan(self.connection, "one", "foil")
        add_scan(self.connection, "one", "nonfoil")
        last = add_scan(self.connection, "one", "nonfoil")
        moved = change_scan_finish(self.connection, last, "foil")
        self.assertEqual(self.entries(), [("one", "foil", 2), ("one", "nonfoil", 1)])
        undo_scan(self.connection, moved)
        self.assertEqual(self.entries(), [("one", "foil", 1), ("one", "nonfoil", 1)])

    def test_invalid_finish_change_rolls_back_original_scan(self):
        scan = add_scan(self.connection, "one")
        with self.assertRaises(sqlite3.IntegrityError):
            change_scan_finish(self.connection, scan, "invalid")
        self.assertEqual(self.entries(), [("one", "nonfoil", 1)])

    def test_confirmation_skip_and_selection_never_auto_log_low_scores(self):
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.6), ("two", 0.5)], self.details)
        self.assertEqual(self.entries(), [])
        workflow.skip()
        self.assertEqual(self.entries(), [])
        workflow.process([("one", 0.6), ("two", 0.5)], self.details)
        workflow.toggle_finish(hold_present=True)
        workflow.select(1, hold_present=True)
        self.assertEqual(self.entries(), [("two", "foil", 1)])
        workflow.undo()
        self.assertEqual(self.entries(), [])

    def test_high_confidence_logs_once_but_ties_require_confirmation(self):
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.93), ("two", 0.45)], self.details)
        self.assertEqual(self.entries(), [("one", "nonfoil", 1)])
        workflow.start_hold()
        workflow.process([("one", 0.95), ("two", 0.94)], self.details)
        self.assertEqual(self.entries(), [("one", "nonfoil", 1)])
        self.assertTrue(workflow.pending)

    def test_toggle_only_moves_the_current_hold_and_undo_follows_it(self):
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.93)], self.details)
        workflow.toggle_finish(hold_present=True)
        self.assertEqual(self.entries(), [("one", "foil", 1)])
        workflow.undo()
        self.assertEqual(self.entries(), [])
        workflow.start_hold()
        workflow.process([("two", 0.93)], self.details)
        workflow.toggle_finish(hold_present=False)
        self.assertEqual(self.entries(), [("two", "foil", 1)])
        self.assertEqual(workflow.finish, "nonfoil")

    def test_finish_resets_when_card_leaves_but_pending_choice_is_preserved(self):
        workflow = ScanWorkflow(self.connection)
        workflow.toggle_finish(hold_present=False)
        workflow.process([("one", 0.6)], self.details)
        workflow.release_hold()
        self.assertEqual(workflow.finish, "foil")
        workflow.select(0, hold_present=False)
        self.assertEqual(self.entries(), [("one", "foil", 1)])
        self.assertEqual(workflow.finish, "nonfoil")

    def test_csv_export_contains_collection_data_and_does_not_overwrite(self):
        add_scan(self.connection, "one")
        path = Path(self.directory.name) / "export.csv"
        export_csv(collection_rows(self.connection), path)
        with path.open(encoding="utf-8-sig", newline="") as source:
            rows = list(csv.DictReader(source))
        self.assertEqual(rows[0]["name"], "First Card")
        self.assertEqual(rows[0]["quantity"], "1")
        self.assertEqual(rows[0]["finish"], "nonfoil")
        with self.assertRaises(FileExistsError):
            export_csv([], path)

    def test_invalid_identifier_confidence_cannot_auto_log(self):
        workflow = ScanWorkflow(self.connection)
        with self.assertRaises(ValueError):
            workflow.process([("one", float("nan"))], self.details)
        self.assertEqual(self.entries(), [])


if __name__ == "__main__":
    unittest.main()
