import io
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import imagehash
import numpy as np
import requests
from PIL import Image

from database import open_database
from printing_identifier import (
    ArtCache, card_art_features, matches_collector_text, rank_printings, reference_details,
    rgb_signature, rgb_similarity,
)


class PrintingIdentifierTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "cards.sqlite3"
        self.cache_path = Path(self.directory.name) / "art"
        connection = open_database(self.path)
        with connection:
            for card_id, code, number, url in [
                ("one", "dsk", "110", "https://cards.scryfall.io/one.jpg"),
                ("two", "m19", "110", "https://cards.scryfall.io/two.jpg"),
            ]:
                connection.execute(
                    "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                    "collector_number, lang, finishes, frame_effects, promo, layout, "
                    "art_image_url, image_uris, card_faces) VALUES (?, 'Murder', ?, ?, ?, "
                    "'en', '[]', '[]', 0, 'normal', ?, '{}', ?)",
                    (card_id, code, code.upper(), number, url, json.dumps([])),
                )
        connection.close()
        self.image = np.zeros((880, 630, 3), dtype=np.uint8)
        self.matches = [("one", 1.0), ("two", 1.0)]

    def test_collector_text_requires_set_and_number_in_same_reading(self):
        self.assertTrue(matches_collector_text(["C 0110\nDSK EN"], "dsk", "110"))
        self.assertTrue(matches_collector_text(["DSK 00110A"], "dsk", "110a"))
        self.assertFalse(matches_collector_text(["DSK", "110"], "dsk", "110"))
        self.assertFalse(matches_collector_text(["M19 110"], "dsk", "110"))
        self.assertFalse(matches_collector_text(["DSK 1110"], "dsk", "110"))

    def test_set_and_number_promote_matching_printing_without_artwork(self):
        with patch("printing_identifier.read_collector_text", return_value=["DSK 0110"]), \
             patch("printing_identifier.compare_artwork") as artwork:
            result = rank_printings(self.image, self.matches, self.path)
        self.assertEqual(result[0], ("one", 0.93))
        self.assertLess(result[1][1], result[0][1])
        artwork.assert_not_called()

    def test_matching_art_promotes_printing_without_high_certainty(self):
        base = imagehash.ImageHash(np.zeros((8, 8), dtype=bool))
        different = imagehash.ImageHash(np.ones((8, 8), dtype=bool))
        color = np.zeros((4, 4, 3), dtype=np.float32)
        with patch("printing_identifier.read_collector_text", return_value=[""]), \
             patch("printing_identifier.card_art_features", return_value=[(base, color, color)]), \
             patch("printing_identifier.imagehash.phash", side_effect=[different, base]), \
             patch("printing_identifier.ArtCache") as cache:
            cache.return_value.get_image.return_value = Image.new("RGB", (20, 20))
            result = rank_printings(self.image, self.matches, self.path)
        self.assertEqual(result[0][0], "two")
        self.assertLess(result[0][1], 0.75)
        self.assertGreater(result[0][1], result[1][1])

    def test_sleeve_art_fallback_ranks_when_standard_art_has_no_match(self):
        first = imagehash.ImageHash(np.zeros((8, 8), dtype=bool))
        second = imagehash.ImageHash(np.ones((8, 8), dtype=bool))
        unrelated = imagehash.ImageHash(np.indices((8, 8)).sum(axis=0) % 2 == 0)
        color = np.zeros((4, 4, 3), dtype=np.float32)
        with patch("printing_identifier.read_collector_text", return_value=[""]), \
             patch("printing_identifier.card_art_features", return_value=[
                 (unrelated, color, color), (second, color, color)
             ]), \
             patch("printing_identifier.imagehash.phash", side_effect=[first, second]), \
             patch("printing_identifier.ArtCache") as cache:
            cache.return_value.get_image.return_value = Image.new("RGB", (20, 20))
            result = rank_printings(self.image, self.matches, self.path)
        self.assertEqual(result[0][0], "two")
        self.assertGreater(result[0][1], result[1][1])
        self.assertLess(result[0][1], 0.75)

    def test_sleeve_art_does_not_override_standard_art_match(self):
        first = imagehash.ImageHash(np.zeros((8, 8), dtype=bool))
        second = imagehash.ImageHash(np.ones((8, 8), dtype=bool))
        color = np.zeros((4, 4, 3), dtype=np.float32)
        with patch("printing_identifier.read_collector_text", return_value=[""]), \
             patch("printing_identifier.card_art_features", return_value=[
                 (first, color, color), (second, color, color)
             ]), \
             patch("printing_identifier.imagehash.phash", side_effect=[first, second]), \
             patch("printing_identifier.ArtCache") as cache:
            cache.return_value.get_image.return_value = Image.new("RGB", (20, 20))
            result = rank_printings(self.image, self.matches, self.path)
        self.assertEqual(result[0][0], "one")
        self.assertEqual(result[1], ("two", 0.45))

    def test_missing_artwork_is_reported_and_leaves_uncertain_candidates(self):
        with patch("printing_identifier.read_collector_text", return_value=[""]), \
             patch("printing_identifier.ArtCache") as cache, \
             patch("printing_identifier.sys.stderr", new_callable=io.StringIO) as errors:
            cache.return_value.get_image.side_effect = requests.ConnectionError("offline")
            result = rank_printings(self.image, self.matches, self.path)
        self.assertIn("artwork comparison incomplete", errors.getvalue())
        self.assertEqual(result, [("one", 0.45), ("two", 0.45)])

    def test_failed_full_card_download_preserves_artwork_score_and_warns(self):
        connection = open_database(self.path)
        with connection:
            connection.execute(
                "UPDATE reference_cards SET normal_image_url=? WHERE scryfall_id='one'",
                ("https://cards.scryfall.io/normal.jpg",),
            )
        connection.close()
        art = Image.new("RGB", (20, 20), (100, 50, 25))
        with patch("printing_identifier.read_collector_text", return_value=[""]), \
             patch("printing_identifier.card_art_features", return_value=[
                 (imagehash.phash(art), rgb_signature(art), rgb_signature(art))
             ]), \
             patch("printing_identifier.ArtCache") as cache, \
             patch("printing_identifier.sys.stderr", new_callable=io.StringIO) as errors:
            cache.return_value.get_image.side_effect = [art, requests.ConnectionError("offline")]
            result = rank_printings(self.image, self.matches, self.path)
        self.assertEqual(result[0][0], "one")
        self.assertGreater(result[0][1], 0.45)
        self.assertIn("artwork comparison incomplete", errors.getvalue())
        self.assertIn("artwork colors only", errors.getvalue())

    def test_artwork_download_limit_is_reported(self):
        with patch("printing_identifier.read_collector_text", return_value=[""]), \
             patch("printing_identifier.ArtCache") as cache, \
             patch("printing_identifier.sys.stderr", new_callable=io.StringIO) as errors:
            cache.return_value.get_image.return_value = None
            result = rank_printings(self.image, self.matches, self.path)
        self.assertIn("download limit reached", errors.getvalue())
        self.assertEqual(result, [("one", 0.45), ("two", 0.45)])

    def test_face_art_urls_are_retained(self):
        connection = open_database(self.path)
        with connection:
            connection.execute(
                "UPDATE reference_cards SET card_faces=? WHERE scryfall_id='one'",
                (json.dumps([{"image_uris": {"art_crop": "https://cards.scryfall.io/back.jpg"}}]),),
            )
        connection.close()
        details = reference_details(self.path, ["one"])
        self.assertEqual(len(details["one"]["art_urls"]), 2)

    def test_cached_art_hash_is_reused_without_network(self):
        self.cache_path.mkdir()
        url = "https://cards.scryfall.io/example.jpg"
        cache = ArtCache(self.cache_path)
        self.addCleanup(cache.close)
        path = self.cache_path / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".jpg")
        Image.new("RGB", (20, 20), "red").save(path)
        with patch.object(cache.session, "get") as request:
            self.assertIsNotNone(cache.get_hash(url))
            request.assert_not_called()

    def test_artwork_ranking_uses_the_cropped_image_and_cached_references(self):
        rng = np.random.default_rng(42)
        art = rng.integers(0, 256, (393, 552, 3), dtype=np.uint8)
        other = rng.integers(0, 256, (393, 552, 3), dtype=np.uint8)
        self.image[95:488, 40:592] = art
        self.cache_path.mkdir()
        for filename, image in [("one.jpg", art), ("two.jpg", other)]:
            url = f"https://cards.scryfall.io/{filename}"
            path = self.cache_path / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".jpg")
            Image.fromarray(image[:, :, ::-1]).save(path, quality=95)
        with patch("printing_identifier.read_collector_text", return_value=[""]), \
             patch("config.ART_CACHE_DIR", self.cache_path), \
             patch("requests.Session.get") as request:
            matches = rank_printings(self.image, self.matches, self.path)
        self.assertEqual(matches[0][0], "one")
        self.assertGreater(matches[0][1], matches[1][1])
        request.assert_not_called()

    def test_rgb_colors_distinguish_printings_with_identical_art(self):
        rng = np.random.default_rng(42)
        art = rng.integers(30, 200, (393, 552, 3), dtype=np.uint8)
        self.image[:] = (190, 60, 30)
        self.image[95:488, 40:592] = art
        different_frame = self.image.copy()
        different_frame[:] = (30, 60, 190)
        different_frame[95:488, 40:592] = art
        connection = open_database(self.path)
        with connection:
            for card_id in ("one", "two"):
                connection.execute(
                    "UPDATE reference_cards SET normal_image_url=? WHERE scryfall_id=?",
                    (f"https://cards.scryfall.io/{card_id}-normal.png", card_id),
                )
        connection.close()
        self.cache_path.mkdir()
        for filename, image in (
            ("one.jpg", art), ("two.jpg", art),
            ("one-normal.png", self.image), ("two-normal.png", different_frame),
        ):
            url = f"https://cards.scryfall.io/{filename}"
            path = self.cache_path / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".jpg")
            Image.fromarray(image[:, :, ::-1]).save(path, format="PNG")
        with patch("printing_identifier.read_collector_text", return_value=[""]), \
             patch("config.ART_CACHE_DIR", self.cache_path), \
             patch("requests.Session.get") as request:
            matches = rank_printings(self.image, self.matches, self.path)
        self.assertEqual(matches[0][0], "one")
        self.assertGreater(matches[0][1], matches[1][1])
        self.assertLess(matches[0][1], 0.75)
        request.assert_not_called()

    def test_rgb_comparison_ignores_brightness_contrast_and_colour_cast(self):
        rng = np.random.default_rng(7)
        art = rng.integers(40, 220, (60, 80, 3)).astype(np.float32)
        webcam = np.clip(art * [0.55, 0.6, 0.8] + [60, 60, 90], 0, 255)  # dim, washed out, blue
        other = rng.integers(40, 220, (60, 80, 3)).astype(np.float32)
        image = lambda pixels: Image.fromarray(pixels.astype(np.uint8))
        same = rgb_similarity(rgb_signature(image(art)), rgb_signature(image(webcam)))
        different = rgb_similarity(rgb_signature(image(art)), rgb_signature(image(other)))
        self.assertGreater(same, 0.99)
        self.assertLess(different, 0.3)

    def test_rgb_comparison_of_a_flat_image_is_neutral(self):
        flat = Image.new("RGB", (20, 20), (120, 80, 40))
        self.assertEqual(rgb_similarity(rgb_signature(flat), rgb_signature(flat)), 0.0)

    def test_unsupported_layout_does_not_use_standard_art_crop(self):
        self.assertEqual(card_art_features(self.image, "adventure"), [])


if __name__ == "__main__":
    unittest.main()
