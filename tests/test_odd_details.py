"""Small things that went wrong around the scanning itself: a card's only finish, quitting by accident,
the copy key after a skip, old card lists, and what the screens say."""

import os
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import app_launcher
import collection_menu
import config
import inventory_sync
import main
import scryfall_import
import updater
from database import open_database
from scan_workflow import ScanWorkflow
from tests_support import add_card, scan_loop, setUpModule  # noqa: F401  (silences sounds and questions)


CARD = {"name": "Card", "set_code": "tst", "set_name": "Test", "collector_number": "10", "normal_urls": []}


class Database(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "collection.db"
        self.connection = open_database(self.path)
        self.addCleanup(self.connection.close)

    def add(self, card_id, finishes='["nonfoil", "foil"]', promo_types="[]"):
        add_card(self.connection, card_id, finishes, promo_types)

    def entries(self):
        return self.connection.execute(
            "SELECT scryfall_id, finish, quantity FROM collection ORDER BY scryfall_id, finish").fetchall()


class OnlyFinishTests(Database):
    def scanned(self, finishes, mode="nonfoil"):
        self.add("one", finishes)
        workflow = ScanWorkflow(self.connection)
        workflow.set_foil_mode(mode)
        workflow.process([("one", 0.99)], {"one": CARD})
        self.assertEqual(workflow.finish, self.entries()[0][1])
        return self.entries()[0][1]

    def test_a_printing_that_only_comes_in_foil_is_recorded_as_foil(self):
        self.assertEqual(self.scanned('["foil"]'), "foil")

    def test_an_etched_only_printing_is_recorded_as_etched(self):
        self.assertEqual(self.scanned('["etched"]'), "etched")

    def test_a_printing_in_both_stays_nonfoil(self):
        self.assertEqual(self.scanned('["nonfoil", "foil"]'), "nonfoil")

    def test_missing_data_changes_nothing(self):
        self.assertEqual(self.scanned("[]"), "nonfoil")

    def test_a_chosen_foil_type_is_kept(self):
        self.assertEqual(self.scanned('["foil"]', "surgefoil"), "surgefoil")

    def test_the_next_card_starts_nonfoil_again(self):
        self.add("one", '["foil"]')
        self.add("two")
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.99)], {"one": CARD})
        workflow.release_hold()
        workflow.process([("two", 0.99)], {"two": CARD})
        self.assertEqual(self.entries(), [("one", "foil", 1), ("two", "nonfoil", 1)])


class LoopTests(Database):
    def test_one_slip_onto_q_or_escape_does_not_close_the_scanner_after_a_scan(self):
        for key in (ord("q"), 27):
            with self.subTest(key=key):
                self.add(f"card{key}")
                seen = scan_loop(self.path, [[(f"card{key}", 0.99)]], [255, 255, 255, key, 255, ord("f"), key, key], CARD)
                self.assertEqual(seen.keys_left, 0)

    def test_q_closes_at_once_when_nothing_was_scanned(self):
        seen = scan_loop(self.path, [], [ord("q"), 255, 255], CARD, corners=None)
        self.assertEqual(seen.keys_left, 2)

    def test_escape_does_not_throw_away_a_choice(self):
        self.add("one")
        seen = scan_loop(self.path, [[("one", 0.7)]], [255, 255, 255, 27, ord("1"), ord("q"), ord("q")], CARD)
        self.assertEqual(self.entries(), [("one", "nonfoil", 1)])
        self.assertEqual(seen.keys_left, 0)

    def test_a_full_disk_does_not_stop_the_scanner_or_lose_the_card(self):
        self.add("one")
        with patch.object(main, "save_capture", side_effect=OSError("No space left")):
            scan_loop(self.path, [[("one", 0.99)]], [255] * 4 + [ord("q")] * 2, CARD)
        self.assertEqual(self.entries(), [("one", "nonfoil", 1)])

    def test_an_error_in_the_second_look_keeps_the_first(self):
        self.add("one")
        with patch.object(main, "same_picture", return_value=True):
            scan_loop(self.path, [[("one", 0.7)], RuntimeError("OCR failed")],
                      [255] * 6 + [ord("1"), ord("q"), ord("q")], CARD, second_look=True)
        self.assertEqual(self.entries(), [("one", "nonfoil", 1)])

    def test_a_skipped_card_is_not_offered_for_a_copy(self):
        said = main.same_card_status(in_view="two", history=[(MagicMock(scryfall_id="one"), CARD)])
        self.assertNotIn("press A", said)
        said = main.same_card_status(in_view="one", history=[(MagicMock(scryfall_id="one"), CARD)])
        self.assertIn("press A", said)


class UndoTests(Database):
    def test_undo_that_cannot_be_done_is_said_not_fatal(self):
        self.add("one")
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.99)], {"one": CARD})
        with self.connection:
            self.connection.execute("DELETE FROM collection")
        workflow.undo()
        self.assertIn("Cannot undo", workflow.status)


class ScreenTests(Database):
    def test_history_shows_the_time_on_this_computer(self):
        moment = datetime(2026, 12, 30, 2, 5, tzinfo=timezone.utc)
        shown = collection_menu.local_time(moment.isoformat(timespec="microseconds"))
        self.assertEqual(shown, moment.astimezone().strftime("%Y-%m-%d %I:%M %p"))
        self.assertNotIn("UTC", shown)

    def test_only_the_numbers_that_exist_are_offered(self):
        self.assertEqual(main.choice_keys(1), "1/Enter")
        self.assertEqual(main.choice_keys(2), "1-2/Enter")
        self.assertEqual(main.choice_keys(3), "1-3/Enter")

    def test_a_refused_scan_is_named(self):
        self.add("one")
        with self.connection:
            for key, value in (("inventory_url", "https://cards.example.com"), ("inventory_token", "t")):
                self.connection.execute("INSERT INTO app_settings VALUES (?, ?)", (key, value))
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.99)], {"one": CARD})
        with self.connection:
            self.connection.execute("UPDATE inventory_outbox SET state='failed', attempts=1, last_error='HTTP 422'")
        self.assertIn("one (TST #10): HTTP 422", inventory_sync.status_lines(self.connection)[-1])
        inventory_sync.retry_failed(self.connection)
        self.assertNotIn("can't reach", inventory_sync.short_status(self.connection))


class CardListAgeTests(Database):
    def setUp(self):
        super().setUp()
        self.cache = self.directory / "cards.gz"
        for patcher in (patch.object(config, "SCRYFALL_CACHE_PATH", self.cache),
                        patch.object(app_launcher, "open_database", side_effect=lambda: open_database(self.path))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def made(self, days_ago):
        self.cache.write_bytes(b"x")
        os.utime(self.cache, (time.time() - days_ago * 86400,) * 2)

    def offer(self, key, result=0):
        with patch.object(app_launcher, "update_screen", return_value=key) as screen, \
             patch.object(app_launcher.scryfall_import, "main", return_value=result) as importer, \
             patch.object(app_launcher.cv2, "destroyAllWindows"):
            app_launcher.offer_newer_cards()
        return screen, importer

    def test_a_fresh_list_asks_nothing(self):
        self.made(3)
        screen, importer = self.offer(ord("y"))
        screen.assert_not_called()
        importer.assert_not_called()

    def test_an_old_list_is_replaced_on_yes(self):
        self.made(45)
        screen, importer = self.offer(ord("y"))
        self.assertIn("45 days", " ".join(screen.call_args_list[0].args[1]))
        self.assertEqual(importer.call_args.args[0], ["--refresh"])

    def test_no_is_remembered_for_a_week(self):
        self.made(45)
        self.offer(ord("n"))
        self.assertEqual(self.offer(ord("n"))[0].call_count, 0)
        with patch.object(app_launcher.time, "time", return_value=time.time() + 8 * 86400):
            self.assertEqual(self.offer(ord("n"))[0].call_count, 1)

    def test_a_failed_download_leaves_the_scanner_usable(self):
        self.made(45)
        screen, _ = self.offer(ord("y"), result=1)
        self.assertIn("still works", " ".join(screen.call_args.args[1]))


class BrokenListTests(Database):
    def test_a_half_downloaded_list_is_refused_and_the_old_one_kept(self):
        import gzip
        self.add("old")
        half = self.directory / "half.tmp"
        whole = gzip.compress(os.urandom(200000))
        half.write_bytes(whole[:len(whole) // 2])
        with patch.object(scryfall_import, "download_to_temporary_file", return_value=half), \
             patch.object(scryfall_import, "open_database", side_effect=lambda: open_database(self.path)):
            self.assertEqual(scryfall_import.main(["--refresh"]), 1)
        self.assertFalse(half.exists())
        self.assertEqual(self.connection.execute("SELECT count(*) FROM reference_cards").fetchone(), (1,))


class UpdateDownloadTests(unittest.TestCase):
    def test_progress_is_shown_and_used_installers_are_removed(self):
        import hashlib
        data = b"a" * (2 * 1024 * 1024)
        reply = MagicMock(is_redirect=False)
        reply.iter_content.return_value = [data[:1024 * 1024], data[1024 * 1024:]]
        reply.__enter__.return_value = reply
        session = MagicMock()
        session.__enter__.return_value = session
        session.get.return_value = reply
        seen = []
        with tempfile.TemporaryDirectory() as directory, patch.object(updater.requests, "Session", return_value=session):
            folder = Path(directory)
            path = updater.download_update(
                {"url": "https://github.com/x", "size": len(data), "digest": hashlib.sha256(data).hexdigest()},
                folder, seen.append)
            self.assertEqual(seen, [0.5, 1.0])
            self.assertTrue(path.is_file())
            (folder / "mine.txt").write_text("kept")
            updater.remove_used_installers(folder)
            self.assertEqual([item.name for item in folder.iterdir()], ["mine.txt"])
        updater.remove_used_installers(folder)  # nothing there any more: nothing happens


if __name__ == "__main__":
    unittest.main()
