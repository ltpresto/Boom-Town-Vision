import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sounds
from database import open_database
from printing_identifier import ocr_all


class SoundSettingTests(unittest.TestCase):
    def test_sound_is_on_by_default_and_remembered(self):
        with tempfile.TemporaryDirectory() as directory:
            connection = open_database(Path(directory) / "collection.db")
            try:
                self.assertTrue(sounds.enabled(connection))
                sounds.set_enabled(connection, False)
                self.assertFalse(sounds.enabled(connection))
                sounds.set_enabled(connection, True)
                self.assertTrue(sounds.enabled(connection))
            finally:
                connection.close()

    def test_unknown_event_is_ignored(self):
        with patch.object(sounds, "threading") as threading:
            sounds.play("nonsense")
        threading.Thread.assert_not_called()


class ParallelOcrTests(unittest.TestCase):
    def test_results_keep_input_order(self):
        with patch("printing_identifier.pytesseract.image_to_string",
                   side_effect=lambda image, **_: f"read {image}"):
            self.assertEqual(ocr_all(["a", "b", "c", "d"], "--psm 7"),
                             ["read a", "read b", "read c", "read d"])
            self.assertEqual(ocr_all(["solo"], "--psm 7"), ["read solo"])


if __name__ == "__main__":
    unittest.main()
