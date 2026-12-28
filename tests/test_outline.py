import unittest
from unittest.mock import patch

import cv2
import numpy as np

import config
import detection
import outline


def drawn_card():
    """A made-up card in the usual layout; no real card picture is kept here."""
    card = np.full((880, 630, 3), 18, dtype=np.uint8)
    cv2.rectangle(card, (30, 30), (600, 830), (150, 120, 70), -1)
    cv2.rectangle(card, (42, 42), (588, 92), (215, 205, 190), -1)
    cv2.putText(card, "Harbor Lookout", (55, 80), cv2.FONT_HERSHEY_DUPLEX, 1.1, (20, 20, 20), 2, cv2.LINE_AA)
    art = np.random.default_rng(5).integers(20, 235, (9, 12, 3), dtype=np.uint8)
    card[100:485, 48:582] = cv2.resize(art, (534, 385), interpolation=cv2.INTER_CUBIC)
    cv2.rectangle(card, (42, 493), (588, 543), (215, 205, 190), -1)
    cv2.rectangle(card, (48, 550), (582, 810), (225, 220, 210), -1)
    for line in range(6):
        cv2.putText(card, "When this enters, draw a card.", (60, 590 + line * 38),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.85, (30, 30, 30), 2, cv2.LINE_AA)
    return card


def scene(corners, background, size=(1920, 1080)):
    frame = np.full((size[1], size[0], 3), background, dtype=np.uint8)
    source = np.float32([[0, 0], [630, 0], [630, 880], [0, 880]])
    matrix = cv2.getPerspectiveTransform(source, np.float32(corners))
    cv2.warpPerspective(drawn_card(), matrix, size, dst=frame, borderMode=cv2.BORDER_TRANSPARENT)
    noise = np.random.default_rng(1).normal(0, 3, frame.shape)
    return np.clip(cv2.GaussianBlur(frame, (0, 0), 1.2) + noise, 0, 255).astype(np.uint8)


CORNERS = np.float32([[690, 160], [1205, 125], [1262, 850], [742, 880]])


class OutlineTests(unittest.TestCase):
    def assert_on_card(self, corners, expected=CORNERS):
        self.assertIsNotNone(corners)
        width = np.linalg.norm(expected[1] - expected[0])
        self.assertLess(np.linalg.norm(corners - expected, axis=1).max() / width, 0.04)

    def test_finds_the_card_on_light_and_dark_tables(self):
        for background in ((190, 200, 205), (95, 120, 150), (24, 24, 26)):
            with self.subTest(background=background):
                self.assert_on_card(detection.detect_card(scene(CORNERS, background)))

    def test_fingers_over_the_edges_do_not_lose_the_card(self):
        frame = scene(CORNERS, (95, 120, 150))
        for x, y in ((680, 560), (1270, 640), (1250, 420)):
            cv2.ellipse(frame, (x, y), (95, 32), 0, 0, 360, (120, 150, 205), -1, cv2.LINE_AA)
        self.assertIsNone(detection.detect_edges(frame))
        self.assert_on_card(detection.detect_card(frame))

    def test_works_with_a_4_to_3_camera(self):
        corners = np.float32([[180, 60], [430, 55], [440, 410], [185, 415]])
        self.assert_on_card(detection.detect_card(scene(corners, (150, 160, 170), (640, 480))), corners)

    def test_an_empty_table_or_a_plain_box_is_not_a_card(self):
        frame = np.full((1080, 1920, 3), (150, 160, 170), dtype=np.uint8)
        self.assertIsNone(detection.detect_card(frame))
        cv2.rectangle(frame, (700, 200), (1201, 900), (60, 70, 40), -1)
        self.assertIsNotNone(detection.detect_edges(frame))
        self.assertIsNone(detection.detect_card(frame))

    def test_binder_mode_only_takes_the_card_under_the_cross(self):
        frame = scene(CORNERS - [600, 0], (95, 120, 150))
        self.assertIsNone(detection.detect_card(frame, centered=True))

    def test_a_missing_model_is_explained(self):
        with patch.object(outline, "_networks", None), \
             patch.object(config, "MODEL_DIR", config.MODEL_DIR / "missing"), \
             self.assertRaisesRegex(RuntimeError, "outline model could not be loaded"):
            outline.find_outline(np.zeros((90, 160, 3), dtype=np.uint8))


if __name__ == "__main__":
    unittest.main()
