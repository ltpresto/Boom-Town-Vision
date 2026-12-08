import unittest
from unittest.mock import patch

import cv2
import numpy as np

import config
from detection import detect_card, flatten_card
from tracker import SteadyTracker


class DetectionTests(unittest.TestCase):
    def test_detects_outline_with_small_gap_in_edge_map(self):
        frame = np.zeros((600, 800, 3), dtype=np.uint8)
        edges = np.zeros(frame.shape[:2], dtype=np.uint8)
        cv2.rectangle(edges, (250, 80), (502, 432), 255, 1)
        edges[80, 376] = 0
        with patch("detection.cv2.Canny", return_value=edges):
            corners = detect_card(frame)
        self.assertIsNotNone(corners)
        x, y, width, height = cv2.boundingRect(corners.astype(np.int32))
        self.assertLess(abs(x - 250), 3)
        self.assertLess(abs(y - 80), 3)
        self.assertLess(abs(width - 253), 3)
        self.assertLess(abs(height - 353), 3)

    def test_gap_fallback_rejects_non_card_outline(self):
        frame = np.zeros((600, 800, 3), dtype=np.uint8)
        edges = np.zeros(frame.shape[:2], dtype=np.uint8)
        cv2.rectangle(edges, (100, 100), (700, 200), 255, 1)
        edges[100, 400] = 0
        with patch("detection.cv2.Canny", return_value=edges):
            self.assertIsNone(detect_card(frame))

    def test_prefers_repaired_outer_card_over_inner_artwork(self):
        frame = np.zeros((600, 800, 3), dtype=np.uint8)
        edges = np.zeros(frame.shape[:2], dtype=np.uint8)
        cv2.rectangle(edges, (250, 80), (502, 432), 255, 1)
        edges[80, 376] = 0
        cv2.rectangle(edges, (275, 140), (475, 280), 255, 1)
        with patch("detection.cv2.Canny", return_value=edges):
            corners = detect_card(frame)
        self.assertIsNotNone(corners)
        x, y, width, height = cv2.boundingRect(corners.astype(np.int32))
        self.assertLess(abs(x - 250), 3)
        self.assertLess(abs(y - 80), 3)
        self.assertLess(abs(width - 253), 3)
        self.assertLess(abs(height - 353), 3)

    def test_repaired_unrelated_outline_does_not_replace_card(self):
        frame = np.zeros((600, 1000, 3), dtype=np.uint8)
        edges = np.zeros(frame.shape[:2], dtype=np.uint8)
        cv2.rectangle(edges, (50, 100), (240, 366), 255, 1)
        cv2.rectangle(edges, (500, 60), (780, 452), 255, 1)
        edges[60, 640] = 0
        with patch("detection.cv2.Canny", return_value=edges):
            corners = detect_card(frame)
        self.assertIsNotNone(corners)
        x, y, width, height = cv2.boundingRect(corners.astype(np.int32))
        self.assertLess(abs(x - 50), 3)
        self.assertLess(abs(y - 100), 3)
        self.assertLess(abs(width - 191), 3)
        self.assertLess(abs(height - 267), 3)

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
