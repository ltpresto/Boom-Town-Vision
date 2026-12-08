import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import main
from database import open_database


class CameraWorkflowTests(unittest.TestCase):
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
            tracker.update.side_effect = [True, False]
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
                 patch.object(main.cv2, "waitKey", side_effect=[255, 255, ord("2"), ord("q")]), \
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
