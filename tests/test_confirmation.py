import io
import unittest
from unittest.mock import patch

import numpy as np
import requests
from PIL import Image

from confirmation import draw_candidates, load_previews


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.matches = [("one", 0.6), ("two", 0.5)]
        self.details = {
            "one": {"name": "First", "set_code": "tst", "collector_number": "1",
                    "normal_urls": ["https://cards.scryfall.io/one.jpg"]},
            "two": {"name": "Second", "set_code": "tst", "collector_number": "2",
                    "normal_urls": ["https://cards.scryfall.io/two.jpg"]},
        }

    def test_candidate_images_are_loaded_and_rendered(self):
        with patch("confirmation.ArtCache") as cache:
            cache.return_value.get_image.return_value = Image.new("RGB", (200, 300), "red")
            previews = load_previews(self.matches, self.details)
        self.assertEqual(len(previews), 2)
        self.assertEqual(len(previews[0]), 1)
        panel = draw_candidates(self.matches, self.details, previews, 800)
        self.assertEqual(panel.shape, (235, 800, 3))
        self.assertGreater(panel[10, 15, 2], panel[10, 15, 0])

    def test_unavailable_images_show_placeholders_and_an_explicit_warning(self):
        with patch("confirmation.ArtCache") as cache, \
             patch("confirmation.sys.stderr", new_callable=io.StringIO) as errors:
            cache.return_value.get_image.side_effect = requests.ConnectionError("offline")
            previews = load_previews(self.matches, self.details)
        self.assertEqual(previews, [[], []])
        self.assertIn("reference image unavailable", errors.getvalue())
        self.assertEqual(draw_candidates(self.matches, self.details, previews, 800).shape,
                         (235, 800, 3))

    def test_unranked_printing_is_shown_as_not_compared(self):
        matches = [("one", None)]
        with patch("confirmation.draw_text", side_effect=lambda image, labels: image) as draw:
            draw_candidates(matches, self.details, [[]], 800)
        self.assertIn("Not compared", [label[0] for label in draw.call_args.args[1]])


if __name__ == "__main__":
    unittest.main()
