import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import inventory_sync
from database import add_scan, open_database
from finishes import (FINISH_CODES, label, next_finish, ordered_finishes, printing_finishes,
                      special_counts)
from scan_workflow import ScanWorkflow

OLD_SCHEMA = """
CREATE TABLE reference_cards (
    scryfall_id TEXT PRIMARY KEY NOT NULL, game TEXT NOT NULL DEFAULT 'magic', oracle_id TEXT,
    name TEXT NOT NULL, set_code TEXT NOT NULL, set_name TEXT NOT NULL,
    collector_number TEXT NOT NULL, lang TEXT NOT NULL, finishes TEXT NOT NULL,
    frame_effects TEXT NOT NULL, promo INTEGER NOT NULL, layout TEXT NOT NULL,
    art_image_url TEXT, normal_image_url TEXT, image_uris TEXT NOT NULL, card_faces TEXT NOT NULL,
    UNIQUE (game, scryfall_id));
CREATE TABLE collection (
    game TEXT NOT NULL DEFAULT 'magic', scryfall_id TEXT NOT NULL,
    finish TEXT NOT NULL DEFAULT 'nonfoil' CHECK (finish IN ('nonfoil', 'foil', 'etched')),
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    date_first_added TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    date_last_scanned TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (game, scryfall_id, finish),
    FOREIGN KEY (game, scryfall_id) REFERENCES reference_cards (game, scryfall_id));
CREATE TABLE scan_history (
    id INTEGER PRIMARY KEY, game TEXT NOT NULL DEFAULT 'magic', scryfall_id TEXT NOT NULL,
    finish TEXT NOT NULL CHECK (finish IN ('nonfoil', 'foil', 'etched')),
    scanned_at TEXT NOT NULL, undone_at TEXT,
    FOREIGN KEY (game, scryfall_id) REFERENCES reference_cards (game, scryfall_id));
CREATE TABLE app_settings (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL);
CREATE TABLE inventory_outbox (
    history_id INTEGER PRIMARY KEY NOT NULL REFERENCES scan_history (id),
    idempotency_key TEXT NOT NULL UNIQUE, candidates TEXT NOT NULL, finish TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending', send_after REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, result TEXT);
INSERT INTO reference_cards VALUES ('one', 'magic', NULL, 'Card', 'tst', 'Test', '1', 'en',
    '["nonfoil","foil"]', '[]', 0, 'normal', NULL, NULL, '{}', '[]');
INSERT INTO collection (scryfall_id, finish, quantity) VALUES ('one', 'foil', 3);
INSERT INTO scan_history (id, scryfall_id, finish, scanned_at) VALUES (7, 'one', 'foil', 't');
INSERT INTO inventory_outbox (history_id, idempotency_key, candidates, finish, send_after)
    VALUES (7, 'k', '[]', 'foil', 0);
"""


def add_card(connection, card_id, name, finishes, promo_types):
    with connection:
        connection.execute(
            "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
            "collector_number, lang, finishes, frame_effects, promo, layout, "
            "image_uris, card_faces, promo_types) VALUES (?, ?, 'tst', 'Test Set', '10', "
            "'en', ?, '[]', 0, 'normal', '{}', '[]', ?)",
            (card_id, name, finishes, promo_types),
        )


class FinishListTests(unittest.TestCase):
    def test_printing_finishes_keep_display_order_and_ignore_other_promo_types(self):
        self.assertEqual(
            printing_finishes('["foil", "nonfoil"]', '["boosterfun", "textured", "surgefoil"]'),
            ["nonfoil", "foil", "surgefoil", "textured"])
        self.assertEqual(printing_finishes("not json", None), [])

    def test_next_finish_wraps_and_starts_over_for_unknown(self):
        self.assertEqual(next_finish(["nonfoil", "foil", "surgefoil"], "surgefoil"), "nonfoil")
        self.assertEqual(next_finish(["foil", "surgefoil"], "nonfoil"), "foil")

    def test_codes_are_unique_and_labelled(self):
        self.assertEqual(len(FINISH_CODES), len(set(FINISH_CODES)))
        self.assertEqual(label("surgefoil"), "Surge foil")
        self.assertEqual(label("mystery"), "mystery")


class SpecialFoilWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.connection = open_database(Path(self.directory.name) / "collection.db")
        self.addCleanup(self.connection.close)
        inventory_sync.ensure_schema(self.connection)
        add_card(self.connection, "surge", "Surge Card", '["nonfoil", "foil"]', '["surgefoil", "galaxyfoil"]')
        add_card(self.connection, "plain", "Plain Card", '["nonfoil"]', '[]')
        self.details = {
            "surge": {"name": "Surge Card", "set_code": "tst", "collector_number": "10"},
            "plain": {"name": "Plain Card", "set_code": "tst", "collector_number": "10"},
        }

    def entries(self):
        return self.connection.execute(
            "SELECT scryfall_id, finish, quantity FROM collection ORDER BY scryfall_id, finish"
        ).fetchall()

    def test_counts_order_special_foils_by_printings_after_the_basics(self):
        add_card(self.connection, "surge2", "Another", '["foil"]', '["surgefoil", "boosterfun"]')
        add_card(self.connection, "halo", "Halo Card", '["foil"]', '["halofoil"]')
        counts = special_counts(self.connection)
        self.assertEqual(counts, {"surgefoil": 2, "galaxyfoil": 1, "halofoil": 1})
        codes = [code for code, _ in ordered_finishes(counts)]
        self.assertEqual(codes[:5], ["nonfoil", "foil", "etched", "surgefoil", "galaxyfoil"])
        self.assertEqual(codes[5], "halofoil")  # ties keep the list order
        self.assertEqual(sorted(codes), sorted(FINISH_CODES))
        self.assertEqual([c for c, _ in ordered_finishes({})], list(FINISH_CODES))

    def test_special_finish_is_stored(self):
        add_scan(self.connection, "surge", "surgefoil")
        self.assertEqual(self.entries(), [("surge", "surgefoil", 1)])
        with self.assertRaises(sqlite3.IntegrityError):
            add_scan(self.connection, "surge", "made-up-foil")

    def test_f_cycles_through_the_finishes_the_held_printing_comes_in(self):
        workflow = ScanWorkflow(self.connection)
        workflow.process([("surge", 0.93)], self.details)
        seen = []
        for _ in range(4):
            workflow.toggle_finish(hold_present=True)
            seen.append(self.entries()[0][1])
        self.assertEqual(seen, ["foil", "surgefoil", "galaxyfoil", "nonfoil"])
        self.assertEqual(workflow.status, "Last scan changed to Non-foil")

    def test_f_falls_back_to_foil_toggle_when_data_lists_one_finish(self):
        workflow = ScanWorkflow(self.connection)
        workflow.process([("plain", 0.93)], self.details)
        workflow.toggle_finish(hold_present=True)
        self.assertEqual(self.entries(), [("plain", "foil", 1)])

    def test_g_mode_sticks_across_cards_until_turned_off(self):
        workflow = ScanWorkflow(self.connection)
        workflow.set_foil_mode("surgefoil")
        workflow.process([("surge", 0.93)], self.details)
        workflow.release_hold()
        workflow.process([("plain", 0.93)], self.details)
        workflow.release_hold()
        self.assertEqual(self.entries(), [("plain", "surgefoil", 1), ("surge", "surgefoil", 1)])
        self.assertEqual(workflow.finish, "surgefoil")
        workflow.toggle_finish(hold_present=False)
        self.assertEqual(workflow.finish, "nonfoil")
        workflow.release_hold()
        self.assertEqual(workflow.finish, "surgefoil")
        workflow.set_foil_mode("nonfoil")
        self.assertEqual(workflow.finish, "nonfoil")

    def test_finish_change_reaches_queued_inventory_scan(self):
        workflow = ScanWorkflow(self.connection)
        with patch("inventory_sync.settings", return_value={"url": "https://inv.example/"}), \
             patch("inventory_sync.auto_add_enabled", return_value=True):
            workflow.process([("surge", 0.93)], self.details)
        workflow.toggle_finish(hold_present=True)
        workflow.toggle_finish(hold_present=True)
        self.assertEqual(
            self.connection.execute("SELECT finish FROM inventory_outbox").fetchone(), ("surgefoil",))


class UpgradeTests(unittest.TestCase):
    def test_old_database_is_upgraded_without_losing_scans(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.db"
            old = sqlite3.connect(path)
            old.executescript(OLD_SCHEMA)
            old.close()
            connection = open_database(path)
            try:
                self.assertEqual(connection.execute(
                    "SELECT scryfall_id, finish, quantity FROM collection").fetchall(), [("one", "foil", 3)])
                self.assertEqual(connection.execute(
                    "SELECT id, finish FROM scan_history").fetchall(), [(7, "foil")])
                self.assertEqual(connection.execute(
                    "SELECT promo_types FROM reference_cards").fetchone(), ("[]",))
                self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone(), (1,))
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
                add_scan(connection, "one", "surgefoil")
                with self.assertRaises(sqlite3.IntegrityError):
                    with connection:
                        connection.execute("INSERT INTO inventory_outbox (history_id, idempotency_key, "
                                           "candidates, finish, send_after) VALUES (999, 'x', '[]', 'foil', 0)")
            finally:
                connection.close()
            open_database(path).close()  # second open is a no-op


if __name__ == "__main__":
    unittest.main()
