import tempfile
import unittest
import sqlite3
from itertools import count
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import imagehash

import camera as camera_module
import main
from database import open_database
from printing_identifier import reference_details_from_connection



def setUpModule():
    # Keep the scan beeps out of test runs.
    silence = patch.object(main.sounds, "play")
    silence.start()
    unittest.addModuleCleanup(silence.stop)
    # Cards are read at once, so the number of camera pictures in a test doesn't depend on timing
    # (test_reading covers reading beside the camera loop).
    at_once = patch.object(main, "while_running", side_effect=lambda job, keep_alive: job())
    at_once.start()
    unittest.addModuleCleanup(at_once.stop)
    # The one-time improvement-data question is covered in test_feedback.
    no_question = patch.object(main, "ask_consent", return_value=False)
    no_question.start()
    unittest.addModuleCleanup(no_question.stop)


class CameraWorkflowTests(unittest.TestCase):
    def test_scanner_cycles_and_remembers_binder_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            device = MagicMock()
            frame = np.zeros((100, 100, 3), dtype=np.uint8)
            device.read.return_value = (True, frame)
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=device), \
                 patch.object(main, "detect_card", return_value=None) as detect, \
                 patch.object(main, "draw_frame", return_value=frame), \
                 patch.object(main.config, "PROCESS_FPS", 1000000000), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", side_effect=[ord("t"), ord("t"), ord("q")]), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            with closing(open_database(path)) as connection:
                self.assertEqual(camera_module.saved_scan_mode(connection), "binder_auto")
            self.assertEqual(detect.call_args_list[0].kwargs, {})
            self.assertEqual(detect.call_args_list[1].kwargs, {"centered": True})

    def test_binder_auto_scans_two_steady_cards_without_rescanning(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            with closing(open_database(path)) as connection:
                camera_module.save_scan_mode(connection, "binder_auto")
                with connection:
                    for card_id in ("one", "two"):
                        connection.execute(
                            "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                            "collector_number, lang, finishes, frame_effects, promo, layout, "
                            "image_uris, card_faces) VALUES (?, ?, 'tst', 'Test', '1', 'en', "
                            "'[]', '[]', 0, 'normal', '{}', '[]')", (card_id, card_id),
                        )
            frame = np.zeros((100, 100, 3), dtype=np.uint8)
            corners = np.array([[10, 10], [80, 10], [80, 90], [10, 90]], dtype=np.float32)
            device = MagicMock()
            device.read.return_value = (True, frame)
            details = {
                card_id: {"name": card_id, "set_code": "tst", "set_name": "Test",
                          "collector_number": "1", "normal_urls": []}
                for card_id in ("one", "two")
            }
            first = imagehash.hex_to_hash("0000000000000000")
            second = imagehash.hex_to_hash("ffffffffffffffff")
            clock = count(step=2)
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=device), \
                 patch.object(main, "detect_card", return_value=corners), \
                 patch("tracker._binder_art_hash", side_effect=[first, first, second, second, second, second]), \
                 patch.object(main, "flatten_card", return_value=frame), \
                 patch.object(main, "save_capture", return_value=Path("capture.png")), \
                 patch.object(main, "identify", side_effect=[[("one", 0.99)], [("two", 0.99)]]) as identify, \
                 patch.object(main, "reference_details", return_value=details), \
                 patch.object(main, "draw_frame", return_value=frame), \
                 patch.object(main.time, "monotonic", side_effect=lambda: next(clock)), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", side_effect=[255, 255, 255, 255, 255, 255, ord("q"), ord("q")]), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            with closing(open_database(path)) as connection:
                self.assertEqual(
                    connection.execute("SELECT scryfall_id, quantity FROM collection ORDER BY scryfall_id").fetchall(),
                    [("one", 1), ("two", 1)],
                )
            self.assertEqual(identify.call_count, 2)

    def test_binder_manual_waits_for_space_for_each_identical_card(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            with closing(open_database(path)) as connection:
                camera_module.save_scan_mode(connection, "binder_manual")
                with connection:
                    connection.execute(
                        "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                        "collector_number, lang, finishes, frame_effects, promo, layout, "
                        "image_uris, card_faces) VALUES ('one', 'One', 'tst', 'Test', '1', "
                        "'en', '[]', '[]', 0, 'normal', '{}', '[]')"
                    )
            frame = np.zeros((100, 100, 3), dtype=np.uint8)
            corners = np.array([[10, 10], [80, 10], [80, 90], [10, 90]], dtype=np.float32)
            device = MagicMock()
            device.read.return_value = (True, frame)
            details = {"one": {"name": "One", "set_code": "tst", "set_name": "Test",
                               "collector_number": "1", "normal_urls": []}}
            clock = count(step=2)
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=device), \
                 patch.object(main, "detect_card", return_value=corners), \
                 patch("tracker._binder_art_hash", return_value=imagehash.hex_to_hash("0000000000000000")), \
                 patch.object(main, "flatten_card", return_value=frame), \
                 patch.object(main, "save_capture", return_value=Path("capture.png")), \
                 patch.object(main, "identify", return_value=[("one", 0.99)]) as identify, \
                 patch.object(main, "reference_details", return_value=details), \
                 patch.object(main, "draw_frame", return_value=frame), \
                 patch.object(main.time, "monotonic", side_effect=lambda: next(clock)), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", side_effect=[32, 255, 255, 255, 255, 32, 255, 255, ord("q"), ord("q")]), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            with closing(open_database(path)) as connection:
                self.assertEqual(
                    connection.execute("SELECT scryfall_id, quantity FROM collection").fetchall(),
                    [("one", 2)],
                )
            self.assertEqual(identify.call_count, 2)

    def test_binder_auto_advances_to_identical_card_after_skipping(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            with closing(open_database(path)) as connection:
                camera_module.save_scan_mode(connection, "binder_auto")
                with connection:
                    connection.execute(
                        "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                        "collector_number, lang, finishes, frame_effects, promo, layout, "
                        "image_uris, card_faces) VALUES ('one', 'One', 'tst', 'Test', '1', "
                        "'en', '[]', '[]', 0, 'normal', '{}', '[]')"
                    )
            rng = np.random.default_rng(42)
            page = rng.integers(15, 100, (600, 1100, 3), dtype=np.uint8)
            card = rng.integers(50, 230, (280, 200, 3), dtype=np.uint8)
            page[160:440, 300:500] = card
            page[160:440, 550:750] = card
            frames = [page[:, :800].copy()] * 2
            frames.extend(page[:, offset:offset + 800].copy() for offset in range(25, 251, 25))
            frames.extend([page[:, 250:1050].copy()] * 3)
            corners = np.float32([[300, 160], [499, 160], [499, 439], [300, 439]])
            device = MagicMock()
            device.read.side_effect = [(True, frame) for frame in frames + frames[-1:]]
            details = {"one": {"name": "One", "set_code": "tst", "set_name": "Test",
                               "collector_number": "1", "normal_urls": []}}
            clock = count(step=2)
            statuses = []

            def draw(image, current_corners, workflow, previews, mode, *_):
                statuses.append(workflow.status)
                return image

            keys = ([255, 255, 255, ord("s")] + [255] * 10
                    + [255, 255, 255, ord("1"), ord("q"), ord("q")])
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=device), \
                 patch.object(main, "detect_card", side_effect=[corners] * 2 + [None] * 10 + [corners] * 4), \
                 patch.object(main, "save_capture", return_value=Path("capture.png")), \
                 patch.object(main, "identify", return_value=[("one", 0.6)]) as identify, \
                 patch.object(main, "reference_details", return_value=details), \
                 patch.object(main, "load_previews", return_value=[[]]), \
                 patch.object(main, "draw_frame", side_effect=draw), \
                 patch.object(main.time, "monotonic", side_effect=lambda: next(clock)), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", side_effect=keys), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            with closing(open_database(path)) as connection:
                self.assertEqual(
                    connection.execute("SELECT scryfall_id, quantity FROM collection").fetchall(),
                    [("one", 1)],
                )
            self.assertEqual(identify.call_count, 2)
            self.assertIn("Skipped - move to next card or press Space to retry", statuses)

    def test_scanner_selects_printing_from_second_page(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            with closing(open_database(path)) as connection:
                with connection:
                    for number, card_id in enumerate(("one", "two", "three", "four", "five", "six"), 1):
                        connection.execute(
                            "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                            "collector_number, lang, finishes, frame_effects, promo, layout, "
                            "image_uris, card_faces) VALUES (?, 'Example Card', 'tst', 'Test', ?, "
                            "'en', '[]', '[]', 0, 'normal', '{}', '[]')",
                            (card_id, str(number)),
                        )
                details = reference_details_from_connection(connection, ["one", "two", "three"])
            frame = np.zeros((100, 100, 3), dtype=np.uint8)
            corners = np.array([[10, 10], [80, 10], [80, 90], [10, 90]], dtype=np.float32)
            device, tracker = MagicMock(), MagicMock()
            device.read.return_value = (True, frame)
            tracker.captured = True
            tracker.update.side_effect = [True, False, False, False, False]
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=device), \
                 patch.object(main, "SteadyTracker", return_value=tracker), \
                 patch.object(main, "detect_card", return_value=corners), \
                 patch.object(main, "flatten_card", return_value=frame), \
                 patch.object(main, "save_capture", return_value=Path("capture.png")), \
                 patch.object(main, "identify", return_value=[("one", 0.6), ("two", 0.5), ("three", 0.4)]), \
                 patch.object(main, "reference_details", return_value=details), \
                 patch.object(main, "load_previews", side_effect=lambda candidates, details: [[] for _ in candidates]), \
                 patch.object(main, "draw_frame", return_value=frame), \
                 patch.object(main.config, "PROCESS_FPS", 1000000000), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", side_effect=[
                     255, 255, ord("4"), 255, ord("n"), 255, ord("1"), ord("q"), ord("q")
                 ]), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            with closing(open_database(path)) as connection:
                self.assertEqual(
                    connection.execute("SELECT scryfall_id, quantity FROM collection").fetchall(),
                    [("four", 1)],
                )
            device.release.assert_called_once()

    def test_scanner_closes_camera_when_update_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            device = MagicMock()
            frame = np.zeros((100, 100, 3), dtype=np.uint8)
            device.read.return_value = (True, frame)
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=device), \
                 patch.object(main, "check_for_updates", return_value=True) as update, \
                 patch.object(main, "detect_card", return_value=None), \
                 patch.object(main, "draw_frame", return_value=frame), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", return_value=ord("b")), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            update.assert_called_once_with(main.WINDOW)
            device.release.assert_called_once()

    def test_flip_setting_applies_to_detection_preview_and_next_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            frame = np.zeros((4, 6, 3), dtype=np.uint8)
            frame[:, 0] = (10, 20, 30)
            flipped = frame[:, ::-1]
            original, reopened = MagicMock(), MagicMock()
            original.read.return_value = (True, frame.copy())
            reopened.read.return_value = (True, frame.copy())
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=original), \
                 patch.object(camera_module, "open_camera", return_value=reopened), \
                 patch.object(main, "detect_card", return_value=None) as detect, \
                 patch.object(main, "draw_frame", side_effect=lambda image, *args: image) as draw, \
                 patch.object(main.config, "PROCESS_FPS", 1000000000), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", side_effect=[ord("k"), ord("x"), 27, ord("q")]), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            self.assertEqual(detect.call_count, 2)
            np.testing.assert_array_equal(detect.call_args_list[0].args[0], frame)
            np.testing.assert_array_equal(detect.call_args_list[1].args[0], flipped)
            np.testing.assert_array_equal(draw.call_args_list[1].args[0], flipped)
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=reopened), \
                 patch.object(main, "detect_card", return_value=None) as detect, \
                 patch.object(main, "draw_frame", side_effect=lambda image, *args: image), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", return_value=ord("q")), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            np.testing.assert_array_equal(detect.call_args.args[0], flipped)
            with closing(open_database(path)) as connection:
                self.assertTrue(camera_module.saved_camera_mirrored(connection))
                with patch.object(camera_module, "open_camera", return_value=reopened), \
                     patch.object(camera_module.cv2, "imshow"), \
                     patch.object(camera_module.cv2, "waitKey", side_effect=[ord("X"), 27]), \
                     patch.object(camera_module.cv2, "getWindowProperty", return_value=1):
                    camera_module.choose_camera(connection, "test", 0)
                self.assertFalse(camera_module.saved_camera_mirrored(connection))

    def test_invalid_mirror_setting_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            with closing(open_database(Path(directory) / "collection.db")) as connection:
                with connection:
                    connection.execute(
                        "INSERT INTO app_settings (key, value) VALUES ('camera_mirrored', 'bad')"
                    )
                with self.assertRaisesRegex(ValueError, "Invalid saved camera mirror setting"):
                    camera_module.saved_camera_mirrored(connection)

    def test_scanner_switches_camera_and_releases_both_devices(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            original, selected = MagicMock(), MagicMock()
            frame = np.zeros((100, 100, 3), dtype=np.uint8)
            original.read.return_value = (True, frame)
            selected.read.return_value = (True, frame)

            def choose(connection, window, index, current):
                current.release()
                return selected, 1

            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=original), \
                 patch.object(main, "choose_camera", side_effect=choose) as selector, \
                 patch.object(main, "detect_card", return_value=None), \
                 patch.object(main, "draw_frame", return_value=frame), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", side_effect=[ord("k"), ord("q")]), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            selector.assert_called_once()
            original.release.assert_called_once()
            selected.release.assert_called_once()
            selected.read.assert_called_once()

    def test_unavailable_saved_camera_opens_selector(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", side_effect=RuntimeError("Camera unavailable")), \
                 patch.object(main, "choose_camera", return_value=(None, 0)) as selector, \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            self.assertIn("Camera unavailable", str(selector.call_args.kwargs["error"]))

    def test_select_camera_retries_failures_and_remembers_success(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            with closing(open_database(path)) as connection:
                original = MagicMock()
                selected = MagicMock()
                with patch.object(camera_module, "open_camera",
                                  side_effect=[RuntimeError("Camera unavailable"), selected]), \
                     patch.object(camera_module.cv2, "imshow"), \
                     patch.object(camera_module.cv2, "waitKey", side_effect=[ord("1"), ord("2")]), \
                     patch.object(camera_module.cv2, "getWindowProperty", return_value=1):
                    result, index = camera_module.choose_camera(connection, "test", 0, original)
                self.assertIs(result, selected)
                self.assertEqual(index, 2)
                original.release.assert_called_once()
            with closing(open_database(path)) as connection:
                self.assertEqual(camera_module.saved_camera_index(connection), 2)

    def test_cancel_reopens_previous_camera(self):
        with tempfile.TemporaryDirectory() as directory:
            with closing(open_database(Path(directory) / "collection.db")) as connection:
                original, reopened = MagicMock(), MagicMock()
                with patch.object(camera_module, "open_camera", return_value=reopened) as opener, \
                     patch.object(camera_module.cv2, "imshow"), \
                     patch.object(camera_module.cv2, "waitKey", return_value=27), \
                     patch.object(camera_module.cv2, "getWindowProperty", return_value=1):
                    result, index = camera_module.choose_camera(connection, "test", 3, original)
                opener.assert_called_once_with(3)
                self.assertIs(result, reopened)
                self.assertEqual(index, 3)
                original.release.assert_called_once()

    def test_failed_save_releases_new_camera(self):
        device = MagicMock()
        connection = MagicMock()
        connection.execute.side_effect = [MagicMock(fetchone=lambda: None),
                                          sqlite3.OperationalError("disk error")]
        with patch.object(camera_module, "open_camera", return_value=device), \
             patch.object(camera_module.cv2, "imshow"), \
             patch.object(camera_module.cv2, "waitKey", return_value=ord("1")), \
             patch.object(camera_module.cv2, "getWindowProperty", return_value=1):
            with self.assertRaisesRegex(sqlite3.OperationalError, "disk error"):
                camera_module.choose_camera(connection, "test", 0)
        device.release.assert_called_once()

    def test_camera_that_cannot_read_frame_is_released(self):
        device = MagicMock()
        device.isOpened.return_value = True
        device.read.return_value = (False, None)
        with patch.object(camera_module.cv2, "VideoCapture", return_value=device):
            with self.assertRaisesRegex(RuntimeError, "could not provide a frame"):
                camera_module.open_camera(2)
        device.release.assert_called_once()

    def test_confirmation_choice_logs_selected_printing_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.db"
            connection = open_database(path)
            with connection:
                for card_id in ("one", "two"):
                    connection.execute(
                        "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                        "collector_number, lang, finishes, frame_effects, promo, layout, "
                        "image_uris, card_faces) VALUES (?, ?, 'tst', 'Test', '1', 'en', "
                        "'[]', '[]', 0, 'normal', '{}', '[]')",
                        (card_id, card_id),
                    )
            connection.close()
            frame = np.zeros((100, 100, 3), dtype=np.uint8)
            corners = np.array([[10, 10], [80, 10], [80, 90], [10, 90]], dtype=np.float32)
            camera = MagicMock()
            camera.read.return_value = (True, frame.copy())
            tracker = MagicMock()
            tracker.captured = True
            tracker.update.side_effect = [True, False, False]
            details = {
                card_id: {"name": card_id, "set_code": "tst", "set_name": "Test",
                          "collector_number": "1", "normal_urls": []}
                for card_id in ("one", "two")
            }
            with patch.object(main, "get_identifier"), \
                 patch.object(main, "open_database", side_effect=lambda: open_database(path)), \
                 patch.object(main, "open_camera", return_value=camera), \
                 patch.object(main, "SteadyTracker", return_value=tracker), \
                 patch.object(main, "detect_card", return_value=corners), \
                 patch.object(main, "flatten_card", return_value=frame), \
                 patch.object(main, "save_capture", return_value=Path("capture.png")), \
                 patch.object(main, "identify", return_value=[("one", 0.6), ("two", 0.5)]), \
                 patch.object(main, "reference_details", return_value=details), \
                 patch.object(main, "load_previews", return_value=[[], []]), \
                 patch.object(main, "draw_frame", return_value=frame), \
                 patch.object(main.config, "PROCESS_FPS", 1000000000), \
                 patch.object(main.cv2, "imshow"), \
                 patch.object(main.cv2, "waitKey", side_effect=[255, 255, ord("2"), ord("q"), ord("q")]), \
                 patch.object(main.cv2, "getWindowProperty", return_value=1), \
                 patch.object(main.cv2, "destroyAllWindows"):
                main.run()
            connection = open_database(path)
            try:
                rows = connection.execute(
                    "SELECT scryfall_id, finish, quantity FROM collection"
                ).fetchall()
            finally:
                connection.close()
            self.assertEqual(rows, [("two", "nonfoil", 1)])
            camera.release.assert_called_once()


if __name__ == "__main__":
    unittest.main()
