import gzip
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ijson

from database import add_scan, open_database, undo_scan
from scryfall_import import cache_is_fresh, import_file


def card(card_id, name="Test Card", lang="en"):
    return {
        "id": card_id,
        "oracle_id": "oracle-1",
        "name": name,
        "set": "tst",
        "set_name": "Test Set",
        "collector_number": "12a",
        "lang": lang,
        "finishes": ["nonfoil", "foil"],
        "frame_effects": ["showcase"],
        "promo": True,
        "layout": "transform",
        "image_uris": {"art_crop": "https://example.test/art", "normal": "https://example.test/normal"},
        "card_faces": [{"name": "Back Face", "image_uris": {"art_crop": "https://example.test/back"}}],
    }


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "cards.jsonl.gz"
        self.connection = open_database(Path(self.directory.name) / "collection.db")
        self.addCleanup(self.connection.close)

    def write_cards(self, cards):
        with gzip.open(self.path, "wt", encoding="utf-8") as output:
            for item in cards:
                output.write(json.dumps(item) + "\n")

    def test_imports_english_and_preserves_printing_and_face_data(self):
        self.write_cards([card("english"), card("french", lang="fr")])
        self.assertEqual(import_file(self.connection, self.path), 1)
        row = self.connection.execute(
            "SELECT game, name, set_code, set_name, collector_number, lang, "
            "finishes, frame_effects, promo, art_image_url, normal_image_url, "
            "image_uris, card_faces FROM reference_cards"
        ).fetchone()
        self.assertEqual(row[:6], ("magic", "Test Card", "tst", "Test Set", "12a", "en"))
        self.assertEqual(json.loads(row[6]), ["nonfoil", "foil"])
        self.assertEqual(json.loads(row[7]), ["showcase"])
        self.assertEqual(row[8:11], (1, "https://example.test/art", "https://example.test/normal"))
        self.assertEqual(json.loads(row[11])["normal"], "https://example.test/normal")
        self.assertEqual(json.loads(row[12])[0]["name"], "Back Face")

    def test_import_keeps_promo_types_and_marks_data_current(self):
        from scryfall_import import reference_data_is_current
        surge = dict(card("surge"), finishes=["foil"], promo_types=["surgefoil", "boosterfun"])
        self.write_cards([surge, card("plain")])
        self.assertFalse(reference_data_is_current(self.connection))
        import_file(self.connection, self.path)
        rows = dict(self.connection.execute("SELECT scryfall_id, promo_types FROM reference_cards"))
        self.assertEqual(json.loads(rows["surge"]), ["surgefoil", "boosterfun"])
        self.assertEqual(json.loads(rows["plain"]), [])
        self.assertTrue(reference_data_is_current(self.connection))

    def test_refresh_updates_reference_and_preserves_owned_obsolete_cards(self):
        self.write_cards([card("owned"), card("removed"), card("updated")])
        import_file(self.connection, self.path)
        with self.connection:
            self.connection.execute("INSERT INTO collection (scryfall_id) VALUES (?)", ("owned",))
        self.write_cards([card("updated", name="New Name")])
        import_file(self.connection, self.path)
        rows = self.connection.execute(
            "SELECT scryfall_id, name FROM reference_cards ORDER BY scryfall_id"
        ).fetchall()
        self.assertEqual(rows, [("owned", "Test Card"), ("updated", "New Name")])
        self.assertEqual(self.connection.execute("SELECT quantity FROM collection").fetchone(), (1,))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.connection:
                self.connection.execute("INSERT INTO collection (scryfall_id) VALUES (?)", ("owned",))

    def test_invalid_or_empty_input_does_not_replace_existing_data(self):
        self.write_cards([card("existing")])
        import_file(self.connection, self.path)
        with gzip.open(self.path, "wt", encoding="utf-8") as output:
            output.write('{"id":')
        with self.assertRaises(ijson.JSONError):
            import_file(self.connection, self.path)
        self.write_cards([card("french", lang="fr")])
        with self.assertRaises(ValueError):
            import_file(self.connection, self.path)
        self.assertEqual(
            self.connection.execute("SELECT scryfall_id FROM reference_cards").fetchall(),
            [("existing",)],
        )

    def test_refresh_preserves_reference_for_undone_history(self):
        self.write_cards([card("old"), card("new")])
        import_file(self.connection, self.path)
        scan = add_scan(self.connection, "old")
        undo_scan(self.connection, scan)
        self.write_cards([card("new")])
        import_file(self.connection, self.path)
        self.assertEqual(
            self.connection.execute(
                "SELECT scryfall_id FROM reference_cards ORDER BY scryfall_id"
            ).fetchall(),
            [("new",), ("old",)],
        )

    def test_cache_age(self):
        self.assertFalse(cache_is_fresh(self.path))
        self.write_cards([])
        self.assertTrue(cache_is_fresh(self.path))
        with patch("scryfall_import.time.time", return_value=self.path.stat().st_mtime + 31 * 86400):
            self.assertFalse(cache_is_fresh(self.path))


if __name__ == "__main__":
    unittest.main()
