import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from ui_text import draw_text, fit_text, load_font


class UiTextTests(unittest.TestCase):
    def test_draws_unicode_text_in_the_requested_color(self):
        image = np.zeros((60, 200, 3), dtype=np.uint8)
        rendered = draw_text(image, [("Jötun", (5, 5), 22, (255, 0, 0), 0)])
        self.assertEqual(rendered.shape, image.shape)
        self.assertGreater(rendered[:, :, 2].max(), 0)
        self.assertEqual(rendered[:, :, 0].max(), 0)

    def test_long_labels_fit_their_column(self):
        text = "A particularly long card name that would overlap its neighbor"
        fitted = fit_text(text, 18, 200)
        self.assertTrue(fitted.endswith("..."))
        self.assertLessEqual(load_font(18).getlength(fitted), 200)

    def test_missing_font_is_reported(self):
        load_font.cache_clear()
        try:
            with patch("config.UI_FONT_PATH", Path("missing-times-font.ttf")):
                with self.assertRaisesRegex(OSError, "Could not load Times New Roman"):
                    load_font(18)
        finally:
            load_font.cache_clear()


if __name__ == "__main__":
    unittest.main()
