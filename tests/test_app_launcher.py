import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app_launcher
from database import open_database


class InstalledAppTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "collection.sqlite3"

    def connection(self):
        return open_database(self.path)

    def test_first_launch_imports_and_failure_can_be_retried(self):
        with patch("app_launcher.open_database", side_effect=self.connection), \
             patch("app_launcher.scryfall_import.main", side_effect=[1, 0]) as importer:
            with self.assertRaisesRegex(RuntimeError, "setup failed"):
                app_launcher.ensure_reference_data()
            app_launcher.ensure_reference_data()
        self.assertEqual(importer.call_count, 2)

    def test_existing_reference_data_is_not_reimported(self):
        connection = self.connection()
        with connection:
            connection.execute(
                "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                "collector_number, lang, finishes, frame_effects, promo, layout, "
                "image_uris, card_faces) VALUES ('one', 'Card', 'tst', 'Test', "
                "'1', 'en', '[]', '[]', 0, 'normal', '{}', '[]')"
            )
            connection.execute(
                "INSERT INTO app_settings (key, value) VALUES ('reference_data_version', ?)",
                (app_launcher.scryfall_import.REFERENCE_DATA_VERSION,),
            )
        connection.close()
        with patch("app_launcher.open_database", side_effect=self.connection), \
             patch("app_launcher.scryfall_import.main") as importer:
            app_launcher.ensure_reference_data()
        importer.assert_not_called()

    def test_older_reference_data_is_reimported_and_failure_does_not_block_launch(self):
        connection = self.connection()
        with connection:
            connection.execute(
                "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                "collector_number, lang, finishes, frame_effects, promo, layout, "
                "image_uris, card_faces) VALUES ('one', 'Card', 'tst', 'Test', "
                "'1', 'en', '[]', '[]', 0, 'normal', '{}', '[]')"
            )
        connection.close()
        with patch("app_launcher.open_database", side_effect=self.connection), \
             patch("app_launcher.scryfall_import.main", return_value=1) as importer:
            app_launcher.ensure_reference_data()
        importer.assert_called_once_with([])

    def test_initialize_does_not_open_camera(self):
        with patch("app_launcher.ensure_reference_data") as ensure, \
             patch("app_launcher.scanner.run") as run:
            self.assertEqual(app_launcher.main(["--initialize"]), 0)
        ensure.assert_called_once()
        run.assert_not_called()

    def test_frozen_app_uses_separate_user_data(self):
        with patch("sys.frozen", True, create=True), \
             patch.dict(os.environ, {"LOCALAPPDATA": self.directory.name}):
            settings = runpy.run_path("config.py")
        base = Path(self.directory.name) / "BOOM TOWN CARDS"
        self.assertEqual(settings["DATABASE_PATH"], base / "data" / "collection.sqlite3")
        self.assertEqual(settings["CAPTURE_DIR"], base / "captures")


if __name__ == "__main__":
    unittest.main()
