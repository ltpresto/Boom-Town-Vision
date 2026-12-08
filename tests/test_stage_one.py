import unittest

import cv2
import numpy as np

import config
from detection import detect_card, flatten_card
from tracker import SteadyTracker


class DetectionTests(unittest.TestCase):
    def test_detects_and_flattens_card(self):
        frame = np.zeros((600, 800, 3), dtype=np.uint8)
        cv2.rectangle(frame, (250, 80), (502, 432), (255, 255, 255), -1)
        corners = detect_card(frame)
        self.assertIsNotNone(corners)
        crop = flatten_card(frame, corners)
        self.assertEqual(crop.shape, (config.CARD_HEIGHT, config.CARD_WIDTH, 3))
        self.assertGreater(crop[config.CARD_HEIGHT // 2, config.CARD_WIDTH // 2, 0], 200)

    def test_rejects_non_card_shape(self):
        frame = np.zeros((600, 800, 3), dtype=np.uint8)
        cv2.rectangle(frame, (100, 100), (700, 200), (255, 255, 255), -1)
        self.assertIsNone(detect_card(frame))

    def test_detects_smaller_card(self):
        frame = np.zeros((600, 800, 3), dtype=np.uint8)
        cv2.rectangle(frame, (300, 200), (420, 368), (255, 255, 255), -1)
        corners = detect_card(frame)
        self.assertIsNotNone(corners)
        x, y, width, height = cv2.boundingRect(corners.astype(np.int32))
        self.assertLess(abs(x - 300), 5)
        self.assertLess(abs(y - 200), 5)
        self.assertLess(abs(width - 120), 5)
        self.assertLess(abs(height - 168), 5)


class SteadyTrackerTests(unittest.TestCase):
    def test_one_capture_per_hold_and_rearms_after_removal(self):
        tracker = SteadyTracker()
        corners = np.array([[10, 10], [73, 10], [73, 98], [10, 98]], dtype=np.float32)
        shape = (600, 800, 3)
        self.assertFalse(tracker.update(corners, shape, 0))
        self.assertTrue(tracker.update(corners, shape, config.STEADY_SECONDS))
        self.assertFalse(tracker.update(corners, shape, 2))
        self.assertFalse(tracker.update(None, shape, 3))
        self.assertFalse(tracker.update(corners, shape, 3.1))
        self.assertFalse(tracker.update(None, shape, 4))
        self.assertFalse(tracker.update(None, shape, 4 + config.REMOVAL_SECONDS + 0.1))
        self.assertFalse(tracker.update(corners, shape, 5))
        self.assertTrue(tracker.update(corners, shape, 5 + config.STEADY_SECONDS))

    def test_movement_restarts_hold(self):
        tracker = SteadyTracker()
        corners = np.array([[10, 10], [73, 10], [73, 98], [10, 98]], dtype=np.float32)
        shape = (600, 800, 3)
        self.assertFalse(tracker.update(corners, shape, 0))
        moved = corners + 40
        self.assertFalse(tracker.update(moved, shape, 0.8))
        self.assertFalse(tracker.update(moved, shape, 1.0))
        self.assertTrue(tracker.update(moved, shape, 2.0))


if __name__ == "__main__":
    unittest.main()
