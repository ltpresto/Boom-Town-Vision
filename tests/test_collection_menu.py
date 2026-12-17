import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collection import scan_history_rows
from collection_menu import CollectionMenu, PAGE_SIZE, show_menu
from database import add_scan, change_scan_finish, open_database, undo_scan


class CollectionMenuTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "collection.db"
        self.connection = open_database(self.path)
        self.addCleanup(lambda: self.connection.close())
        with self.connection:
            for index in range(PAGE_SIZE + 2):
                self.connection.execute(
                    "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                    "collector_number, lang, finishes, frame_effects, promo, layout, "
                    "image_uris, card_faces) VALUES (?, ?, 'tst', 'Test', '1', 'en', "
                    "'[]', '[]', 0, 'normal', '{}', '[]')",
                    (str(index), f"Card {index}"),
                )

    def test_collection_and_history_are_paginated_and_switchable(self):
        for index in range(PAGE_SIZE + 2):
            add_scan(self.connection, str(index))
        menu = CollectionMenu(self.connection)
        menu.refresh()
        self.assertEqual((menu.view, menu.total, menu.pages), ("collection", PAGE_SIZE + 2, 2))
        first_page = [row[1] for row in menu.rows]
        menu.move(1)
        second_page = [row[1] for row in menu.rows]
        self.assertEqual(len(set(first_page + second_page)), PAGE_SIZE + 2)
        self.assertEqual(menu.draw().shape, (600, 800, 3))
        menu.switch("history")
        self.assertEqual((menu.page, menu.total), (0, PAGE_SIZE + 2))
        self.assertEqual(menu.rows[0][1], str(PAGE_SIZE + 1))
        menu.move(1)
        self.assertEqual(len(menu.rows), 2)
        menu.move(1)
        self.assertEqual(menu.page, 1)
        menu.switch("collection")
        self.assertEqual(menu.page, 0)

    def test_collection_counts_cards_including_duplicates(self):
        add_scan(self.connection, "0")
        add_scan(self.connection, "0")
        add_scan(self.connection, "1", "foil")
        menu = CollectionMenu(self.connection)
        menu.refresh()
        self.assertEqual((menu.total, menu.cards), (2, 3))

    def test_history_persists_finish_corrections_and_marks_undo(self):
        first = add_scan(self.connection, "0")
        second = add_scan(self.connection, "0")
        original_time = second.scanned_at
        corrected = change_scan_finish(self.connection, second, "foil")
        self.assertEqual(corrected.history_id, second.history_id)
        rows = scan_history_rows(self.connection, 10)
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0][6], rows[0][7], rows[0][8]), ("foil", original_time, None))
        undo_scan(self.connection, corrected)
        rows = scan_history_rows(self.connection, 10)
        self.assertIsNotNone(rows[0][8])
        self.assertIsNone(rows[1][8])
        self.connection.close()
        self.connection = open_database(self.path)
        self.assertEqual(len(scan_history_rows(self.connection, 10)), 2)
        undo_scan(self.connection, first)

    def test_legacy_collection_is_preserved_without_inventing_history(self):
        with self.connection:
            self.connection.execute(
                "INSERT INTO collection (scryfall_id, quantity) VALUES ('0', 3)"
            )
            self.connection.execute("DROP TABLE scan_history")
        self.connection.close()
        self.connection = open_database(self.path)
        menu = CollectionMenu(self.connection)
        menu.refresh()
        self.assertEqual(menu.rows[0][7], 3)
        menu.switch("history")
        self.assertEqual(menu.total, 0)

    def test_missing_history_record_rolls_back_undo(self):
        scan = add_scan(self.connection, "0")
        with self.connection:
            self.connection.execute("DELETE FROM scan_history WHERE id=?", (scan.history_id,))
        with self.assertRaisesRegex(RuntimeError, "history entry"):
            undo_scan(self.connection, scan)
        self.assertEqual(
            self.connection.execute("SELECT quantity FROM collection WHERE scryfall_id='0'").fetchone(),
            (1,),
        )

    def test_menu_keys_switch_views_and_return_to_scanner(self):
        menu = CollectionMenu(self.connection)
        with patch("collection_menu.cv2.imshow"), \
             patch("collection_menu.cv2.waitKey", side_effect=[ord("h"), ord("m")]), \
             patch("collection_menu.cv2.getWindowProperty", return_value=1):
            self.assertFalse(show_menu(menu, "test"))
        self.assertEqual(menu.view, "history")


if __name__ == "__main__":
    unittest.main()
