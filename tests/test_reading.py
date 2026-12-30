import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

import config
import inventory_sync
import main
import outline
import reading
from database import open_database
from detection import detect_card
from scan_workflow import ScanWorkflow
from tracker import SteadyTracker

SHAPE = (600, 800, 3)
CORNERS = np.float32([[250, 80], [502, 80], [502, 432], [250, 432]])


def picture(seed):
    small = np.random.default_rng(seed).integers(20, 230, (15, 20, 3), dtype=np.uint8)
    return cv2.resize(small, (800, 600), interpolation=cv2.INTER_CUBIC)


def database(directory, *ids):
    path = Path(directory) / "collection.db"
    with closing(open_database(path)) as connection, connection:
        for card_id in ids:
            connection.execute(
                "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, collector_number, lang, "
                "finishes, frame_effects, promo, layout, image_uris, card_faces) "
                "VALUES (?, ?, 'tst', 'Test', '1', 'en', '[]', '[]', 0, 'normal', '{}', '[]')", (card_id, card_id))
    return path


class StackingTests(unittest.TestCase):
    def setUp(self):
        self.tracker = SteadyTracker()
        self.first, self.second = picture(1), picture(2)

    def update(self, now, frame, corners=CORNERS, **options):
        return self.tracker.update(corners, SHAPE, now, frame, **options)

    def test_a_card_laid_on_top_is_captured_once(self):
        self.assertFalse(self.update(0, self.first))
        self.assertTrue(self.update(1, self.first))
        self.assertFalse(self.tracker.on_top)
        self.assertFalse(self.update(2, self.first))
        self.assertFalse(self.update(3, self.second))
        self.assertTrue(self.update(4, self.second))
        self.assertTrue(self.tracker.on_top)
        self.assertFalse(self.update(5, self.second))
        self.assertFalse(self.update(8, self.second))

    def test_a_passing_hand_is_not_a_new_card(self):
        self.update(0, self.first)
        self.assertTrue(self.update(1, self.first))
        self.assertFalse(self.update(2, self.second))
        self.assertFalse(self.update(2.2, self.first))
        self.assertFalse(self.update(4, self.first))

    def test_nothing_is_captured_while_a_choice_is_open(self):
        self.update(0, self.first)
        self.assertTrue(self.update(1, self.first))
        self.assertFalse(self.update(2, self.second, allow_capture=False))
        self.assertFalse(self.update(4, self.second, allow_capture=False))
        self.assertTrue(self.update(4.1, self.second))

    def test_a_short_dropout_does_not_restart_the_hold(self):
        self.assertFalse(self.update(0, self.first))
        self.assertFalse(self.update(0.4, self.first, corners=None))
        self.assertTrue(self.update(config.STEADY_SECONDS, self.first))

    def test_an_unread_card_is_looked_at_again_until_it_leaves(self):
        self.update(0, self.first)
        self.assertTrue(self.update(1, self.first))
        self.tracker.look_again(1)
        self.assertFalse(self.update(1.1, self.first))
        self.assertFalse(self.update(2, self.first))
        self.assertTrue(self.update(1.1 + config.LOOK_AGAIN_SECONDS + config.STEADY_SECONDS, self.first))
        self.assertEqual(self.tracker.looks, 2)
        self.update(6, self.first, corners=None)
        self.update(7, self.first, corners=None)
        self.assertEqual(self.tracker.looks, 0)


class ReadingTests(unittest.TestCase):
    def test_the_sharpest_picture_of_the_hold_is_read(self):
        sharp, blurred = picture(3), cv2.GaussianBlur(picture(3), (0, 0), 6)
        hold = reading.HoldFrames()
        hold.add(blurred, CORNERS, 1.0)
        hold.add(sharp, CORNERS, 1.1)
        hold.add(blurred, CORNERS, 1.2)
        self.assertIs(hold.sharpest(CORNERS, 1.0)[0], sharp)
        self.assertIs(hold.sharpest(CORNERS, 1.15)[0], blurred)
        self.assertIsNone(hold.sharpest(CORNERS + 200, 1.0))

    def test_the_picture_goes_on_while_a_card_is_read(self):
        shown = threading.Event()
        self.assertEqual(reading.while_running(lambda: shown.wait(5), shown.set), True)
        with self.assertRaisesRegex(RuntimeError, "broken"):
            reading.while_running(MagicMock(side_effect=RuntimeError("broken")), lambda: None)

    def test_the_more_certain_reading_wins(self):
        unsure = ([("one", 0.6), ("two", 0.5)], {}, None)
        tied = ([("one", 0.92), ("two", 0.91)], {}, None)
        sure = ([("one", 0.91)], {}, None)
        nothing = ([], {}, None)
        self.assertIs(reading.better(unsure, sure), sure)
        self.assertIs(reading.better(sure, tied), sure)
        self.assertIs(reading.better(nothing, unsure), unsure)
        self.assertIs(reading.better(unsure, nothing), unsure)

    def test_the_drawn_outline_is_steady_but_follows_a_moved_card(self):
        view = reading.OutlineView()
        view.update(CORNERS, SHAPE, 0)
        self.assertLess(np.abs(view.update(CORNERS + 5, SHAPE, 0.1) - CORNERS).max(), 3)
        np.testing.assert_array_equal(view.update(CORNERS + 60, SHAPE, 0.2), CORNERS + 60)
        self.assertIsNotNone(view.update(None, SHAPE, 0.3))
        self.assertIsNone(view.update(None, SHAPE, 1))


class CameraLoopTests(unittest.TestCase):
    def run_scanner(self, path, frames, readings, keys):
        device = MagicMock()
        device.read.side_effect = [(frame is not None, frame) for frame in frames + [frames[-1]] * 50]
        details = {card_id: {"name": card_id, "set_code": "tst", "set_name": "Test", "collector_number": "1",
                             "normal_urls": []} for card_id in ("one", "two")}
        clock = iter(np.arange(0, 1000, 0.5))
        statuses = []

        def draw(image, corners, workflow, *_):
            statuses.append(workflow.status)
            return image

        with patch.object(main, "get_identifier"), \
             patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
             patch.object(main, "open_camera", return_value=device), \
             patch.object(main, "ask_consent", return_value=False), \
             patch.object(main.sounds, "play") as beep, \
             patch.object(main, "while_running", side_effect=lambda job, keep_alive: job()), \
             patch.object(main, "detect_card", return_value=CORNERS), \
             patch.object(main, "detect_edges", return_value=None), \
             patch.object(main, "save_capture", return_value=Path("capture.png")), \
             patch.object(main, "identify", side_effect=readings) as identify, \
             patch.object(main, "reference_details", return_value=details), \
             patch.object(main, "draw_frame", side_effect=draw), \
             patch.object(main.time, "monotonic", side_effect=lambda: float(next(clock))), \
             patch.object(main.time, "sleep"), \
             patch.object(main.cv2, "imshow"), \
             patch.object(main.cv2, "waitKey", side_effect=keys), \
             patch.object(main.cv2, "getWindowProperty", return_value=1), \
             patch.object(main.cv2, "destroyAllWindows"):
            main.run()
        with closing(sqlite3.connect(path)) as connection:
            rows = connection.execute("SELECT scryfall_id, quantity FROM collection ORDER BY 1").fetchall()
        return rows, identify, statuses, [call.args[0] for call in beep.call_args_list]

    def test_a_stack_is_scanned_without_taking_cards_away(self):
        with tempfile.TemporaryDirectory() as directory:
            path = database(directory, "one", "two")
            frames = [picture(1)] * 6 + [picture(2)] * 8
            rows, identify, _, beeps = self.run_scanner(
                path, frames, [[("one", 0.99)], [("two", 0.99)]], [255] * 15 + [ord("q")] * 2)
        self.assertEqual(rows, [("one", 1), ("two", 1)])
        self.assertEqual(identify.call_count, 2)
        self.assertEqual(beeps, ["added", "added"])

    def test_glare_never_adds_the_same_card_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            path = database(directory, "one", "two")
            frames = [picture(1)] * 6 + [picture(2)] * 8
            rows, identify, statuses, _ = self.run_scanner(
                path, frames, [[("one", 0.99)], [("one", 0.99)]], [255] * 15 + [ord("q")] * 2)
        self.assertEqual(rows, [("one", 1)])
        self.assertEqual(identify.call_count, 2)
        self.assertIn("Same card as before - press A to add one more copy", statuses)

    def test_an_unreadable_card_is_tried_again_by_itself(self):
        with tempfile.TemporaryDirectory() as directory:
            path = database(directory, "one", "two")
            rows, identify, _, beeps = self.run_scanner(
                path, [picture(1)] * 30, [[], [], [("one", 0.99)]], [255] * 29 + [ord("q")] * 2)
        self.assertEqual(rows, [("one", 1)])
        self.assertEqual(identify.call_count, 3)
        self.assertEqual(beeps, ["nomatch", "added"])

    def test_a_failed_reading_does_not_close_the_scanner(self):
        with tempfile.TemporaryDirectory() as directory:
            path = database(directory, "one", "two")
            frames = [picture(1)] * 6 + [picture(2)] * 8
            rows, _, statuses, _ = self.run_scanner(
                path, frames, [RuntimeError("Tesseract OCR failed"), [("two", 0.99)]], [255] * 15 + [ord("q")] * 2)
        self.assertEqual(rows, [("two", 1)])
        self.assertIn("Could not read the card: Tesseract OCR failed", statuses)

    def test_an_unreadable_card_beeps_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = database(directory, "one", "two")
            rows, identify, statuses, beeps = self.run_scanner(
                path, [picture(1)] * 70, [[]] * 20, [255] * 75 + [ord("q")] * 2)
        self.assertEqual(rows, [])
        self.assertEqual(identify.call_count, config.MAX_LOOKS)
        self.assertEqual(beeps, ["nomatch"])
        self.assertIn("take it away", statuses[-1])

    def test_a_few_missed_pictures_do_not_close_the_scanner(self):
        with tempfile.TemporaryDirectory() as directory:
            path = database(directory, "one", "two")
            rows, *_ = self.run_scanner(
                path, [picture(1), None, None] + [picture(1)] * 5, [[("one", 0.99)]], [255] * 6 + [ord("q")] * 2)
        self.assertEqual(rows, [("one", 1)])


class CopyTests(unittest.TestCase):
    def test_a_adds_a_copy_with_the_same_finish_and_undo_removes_only_that(self):
        with tempfile.TemporaryDirectory() as directory, \
             closing(open_database(database(directory, "one"))) as connection:
            workflow = ScanWorkflow(connection)
            self.assertFalse(workflow.add_copy())
            details = {"one": {"name": "One", "set_code": "tst", "set_name": "Test", "collector_number": "1"}}
            workflow.finish = "foil"
            workflow.process([("one", 0.99)], details)
            workflow.finish = "nonfoil"
            self.assertTrue(workflow.add_copy())
            self.assertIn("2 in a row", workflow.status)
            rows = connection.execute("SELECT finish, quantity FROM collection").fetchall()
            self.assertEqual(rows, [("foil", 2)])
            self.assertEqual(workflow.finish, "nonfoil")
            workflow.undo()
            self.assertEqual(connection.execute("SELECT quantity FROM collection").fetchall(), [(1,)])


class InventoryTroubleTests(unittest.TestCase):
    CONF = {"url": "https://inventory.invalid", "token": "t", "ca_file": None}

    def test_a_busy_server_keeps_the_scan_for_later(self):
        for status in (408, 425, 429, 500):
            session = MagicMock()
            session.post.return_value.status_code = status
            with self.subTest(status=status), self.assertRaises(ConnectionError):
                inventory_sync.post_scan(self.CONF, "key", [("one", 1.0)], "nonfoil", session)

    def test_trouble_is_shown_in_the_window(self):
        with tempfile.TemporaryDirectory() as directory, \
             closing(open_database(database(directory, "one"))) as connection:
            with connection:
                inventory_sync._set(connection, "inventory_url", self.CONF["url"])
                inventory_sync._set(connection, "inventory_token", "t")
            self.assertEqual(inventory_sync.short_status(connection), "Inventory: auto-add ON")
            workflow = ScanWorkflow(connection)
            details = {"one": {"name": "One", "set_code": "tst", "set_name": "Test", "collector_number": "1"}}
            workflow.process([("one", 0.99)], details)
            self.assertEqual(inventory_sync.short_status(connection), "Inventory: auto-add ON, 1 waiting")
            session = MagicMock()
            session.post.return_value.status_code = 503
            inventory_sync.send_due(connection, self.CONF, now=1e12, session=session, log=lambda *_, **__: None)
            self.assertIn("can't reach it", inventory_sync.short_status(connection))
            session.post.return_value.status_code = 422
            inventory_sync.send_due(connection, self.CONF, now=1e13, session=session, log=lambda *_, **__: None)
            self.assertIn("1 NOT ACCEPTED", inventory_sync.short_status(connection))
            self.assertIn("TOKEN REFUSED", inventory_sync.short_status(connection, refused=True))


if __name__ == "__main__":
    unittest.main()
