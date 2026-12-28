import unittest
from unittest.mock import patch

import cv2
import imagehash
import numpy as np

import config
import detection
from detection import detect_edges as detect_card, expanded_card_corners, flatten_card
from tracker import BinderTracker, SteadyTracker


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

    def test_normal_reduced_resolution_fallback_recovers_card_and_rejects_other_shapes(self):
        original_find = detection._find_card_corners

        def find_only_at_reduced_resolution(edges, *args, **kwargs):
            if edges.shape[1] > config.DETECTION_FALLBACK_WIDTH:
                return None
            return original_find(edges, *args, **kwargs)

        for rectangle, expected in [(((500, 160), (1004, 864)), True),
                                    (((200, 200), (1400, 400)), False)]:
            with self.subTest(rectangle=rectangle):
                frame = np.zeros((1200, 1600, 3), dtype=np.uint8)
                cv2.rectangle(frame, *rectangle, (255, 255, 255), -1)
                with patch("detection._find_card_corners", side_effect=find_only_at_reduced_resolution):
                    corners = detect_card(frame)
                if expected:
                    self.assertIsNotNone(corners)
                    x, y, width, height = cv2.boundingRect(corners.astype(np.int32))
                    self.assertLess(abs(x - 500), 8)
                    self.assertLess(abs(y - 160), 8)
                    self.assertLess(abs(width - 505), 8)
                    self.assertLess(abs(height - 705), 8)
                else:
                    self.assertIsNone(corners)

    def test_normal_detection_does_not_use_fallback_when_card_found(self):
        frame = np.zeros((1200, 1600, 3), dtype=np.uint8)
        cv2.rectangle(frame, (500, 160), (1004, 864), (255, 255, 255), -1)
        with patch("detection._find_reduced_card") as fallback:
            self.assertIsNotNone(detect_card(frame))
        fallback.assert_not_called()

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

    def test_binder_targets_centered_card_not_largest_neighbor(self):
        frame = np.zeros((600, 1000, 3), dtype=np.uint8)
        edges = np.zeros(frame.shape[:2], dtype=np.uint8)
        cv2.rectangle(edges, (10, 40), (290, 432), 255, 1)
        cv2.rectangle(edges, (400, 150), (600, 430), 255, 1)
        with patch("detection.cv2.Canny", return_value=edges):
            normal = detect_card(frame)
            binder = detect_card(frame, centered=True)
        self.assertLess(cv2.boundingRect(normal.astype(np.int32))[0], 20)
        self.assertLess(abs(cv2.boundingRect(binder.astype(np.int32))[0] - 400), 3)

    def test_binder_does_not_select_off_center_card(self):
        frame = np.zeros((600, 1000, 3), dtype=np.uint8)
        edges = np.zeros(frame.shape[:2], dtype=np.uint8)
        cv2.rectangle(edges, (10, 40), (290, 432), 255, 1)
        with patch("detection.cv2.Canny", return_value=edges):
            self.assertIsNone(detect_card(frame, centered=True))

    def test_binder_finds_centered_low_contrast_card_at_multiple_resolutions(self):
        frame = np.full((600, 800, 3), 10, dtype=np.uint8)
        cv2.rectangle(frame, (300, 160), (500, 440), (45, 45, 45), -1)
        self.assertIsNone(detect_card(frame))
        for scale in (1, 2):
            with self.subTest(scale=scale):
                image = cv2.resize(frame, None, fx=scale, fy=scale)
                corners = detect_card(image, centered=True)
                self.assertIsNotNone(corners)
                x, y, width, height = cv2.boundingRect(np.rint(corners / scale).astype(np.int32))
                self.assertLess(abs(x - 300), 4)
                self.assertLess(abs(y - 160), 4)
                self.assertLess(abs(width - 201), 4)
                self.assertLess(abs(height - 281), 4)

    def test_binder_dim_fallback_prefers_outer_card_over_artwork(self):
        frame = np.full((600, 800, 3), 10, dtype=np.uint8)
        cv2.rectangle(frame, (300, 100), (500, 380), (45, 45, 45), -1)
        cv2.rectangle(frame, (310, 175), (490, 305), (210, 210, 210), -1)
        normal = detect_card(frame)
        binder = detect_card(frame, centered=True)
        self.assertLess(cv2.boundingRect(normal.astype(np.int32))[3], 150)
        self.assertGreater(cv2.boundingRect(binder.astype(np.int32))[3], 270)

    def test_binder_dim_fallback_ignores_off_center_and_landscape_shapes(self):
        frame = np.full((600, 800, 3), 10, dtype=np.uint8)
        cv2.rectangle(frame, (50, 100), (250, 380), (45, 45, 45), -1)
        self.assertIsNone(detect_card(frame, centered=True))
        cv2.rectangle(frame, (300, 225), (500, 365), (45, 45, 45), -1)
        self.assertIsNone(detect_card(frame, centered=True))

    def test_binder_wider_crop_requires_room_in_frame(self):
        frame = np.zeros((600, 800, 3), dtype=np.uint8)
        corners = np.float32([[250, 80], [502, 80], [502, 432], [250, 432]])
        expanded = expanded_card_corners(frame, corners, config.BINDER_CROP_MARGIN)
        self.assertIsNotNone(expanded)
        self.assertLess(expanded[0, 0], corners[0, 0])
        self.assertLess(expanded[0, 1], corners[0, 1])
        self.assertIsNone(expanded_card_corners(frame, corners - [0, 80],
                                               config.BINDER_CROP_MARGIN))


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


class BinderTrackerTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((600, 800, 3), dtype=np.uint8)
        self.corners = np.array([[250, 80], [502, 80], [502, 432], [250, 432]],
                                dtype=np.float32)
        self.first = imagehash.hex_to_hash("0000000000000000")
        self.second = imagehash.hex_to_hash("ffffffffffffffff")

    def update(self, tracker, now, corners=True, allow_capture=True):
        return tracker.update(self.corners if corners else None, self.frame.shape, now,
                              self.frame, allow_capture=allow_capture)

    def test_manual_scans_once_per_space_even_after_removal(self):
        tracker = BinderTracker(automatic=False)
        with patch("tracker._binder_art_hash", return_value=self.first):
            self.assertFalse(self.update(tracker, 0))
            self.assertFalse(self.update(tracker, 2))
            tracker.arm()
            self.assertFalse(self.update(tracker, 3))
            self.assertTrue(self.update(tracker, 4))
            self.assertFalse(self.update(tracker, 5))
            self.assertFalse(self.update(tracker, 6, corners=False))
            self.assertFalse(self.update(tracker, 7, corners=False))
            self.assertFalse(self.update(tracker, 8))
            self.assertFalse(self.update(tracker, 9))
            tracker.arm()
            self.assertFalse(self.update(tracker, 10))
            self.assertTrue(self.update(tracker, 11))

    def test_auto_requires_stable_changed_art_and_never_rescans_same_card(self):
        tracker = BinderTracker(automatic=True)
        with patch("tracker._binder_art_hash", return_value=self.first) as art_hash:
            self.assertFalse(self.update(tracker, 0))
            self.assertTrue(self.update(tracker, 1))
            self.assertFalse(self.update(tracker, 2))
            self.assertFalse(self.update(tracker, 3, corners=False))
            self.assertFalse(self.update(tracker, 4, corners=False))
            self.assertFalse(self.update(tracker, 5))
            self.assertFalse(self.update(tracker, 6))
            art_hash.return_value = self.second
            self.assertFalse(self.update(tracker, 7))
            self.assertFalse(self.update(tracker, 8, allow_capture=False))
            self.assertTrue(self.update(tracker, 9))
            self.assertFalse(self.update(tracker, 10))
            tracker.arm()
            self.assertFalse(self.update(tracker, 11))
            self.assertTrue(self.update(tracker, 12))

    def test_brief_visual_change_does_not_trigger_scan(self):
        tracker = BinderTracker(automatic=True)
        with patch("tracker._binder_art_hash", return_value=self.first) as art_hash:
            self.assertFalse(self.update(tracker, 0))
            self.assertTrue(self.update(tracker, 1))
            art_hash.return_value = self.second
            self.assertFalse(self.update(tracker, 2))
            art_hash.return_value = self.first
            self.assertFalse(self.update(tracker, 3))
            self.assertFalse(self.update(tracker, 4))

    def test_auto_compares_real_artwork_hashes_under_lighting_change(self):
        rng = np.random.default_rng(42)
        first = rng.integers(30, 190, self.frame.shape, dtype=np.uint8)
        second = rng.integers(30, 190, self.frame.shape, dtype=np.uint8)
        bright = cv2.convertScaleAbs(first, alpha=1.2, beta=10)
        tracker = BinderTracker(automatic=True)
        self.assertFalse(tracker.update(self.corners, first.shape, 0, first))
        self.assertTrue(tracker.update(self.corners, first.shape, 1, first))
        self.assertFalse(tracker.update(self.corners, bright.shape, 2, bright))
        self.assertFalse(tracker.update(self.corners, bright.shape, 3, bright))
        self.assertFalse(tracker.update(self.corners, second.shape, 4, second))
        self.assertTrue(tracker.update(self.corners, second.shape, 5, second))

    def test_auto_scans_identical_copies_after_tracking_page_movement(self):
        rng = np.random.default_rng(42)
        page = rng.integers(15, 100, (600, 1100, 3), dtype=np.uint8)
        card = rng.integers(50, 230, (280, 200, 3), dtype=np.uint8)
        page[160:440, 300:500] = card
        page[160:440, 550:750] = card
        corners = np.float32([[300, 160], [499, 160], [499, 439], [300, 439]])
        frame = page[:, :800].copy()
        tracker = BinderTracker(automatic=True)
        self.assertFalse(tracker.update(corners, frame.shape, 0, frame))
        self.assertTrue(tracker.update(corners, frame.shape, 1, frame))
        self.assertFalse(tracker.update(corners, frame.shape, 2, frame))
        for index, offset in enumerate(range(25, 251, 25)):
            frame = page[:, offset:offset + 800].copy()
            self.assertFalse(tracker.update(None, frame.shape, 2.2 + index * 0.2, frame))
        self.assertFalse(tracker.update(corners, frame.shape, 5, frame, allow_capture=False))
        self.assertFalse(tracker.update(corners, frame.shape, 6, frame, allow_capture=False))
        self.assertTrue(tracker.update(corners, frame.shape, 7, frame))
        self.assertFalse(tracker.update(corners, frame.shape, 8, frame))

    def test_auto_does_not_rescan_same_card_after_panning_back(self):
        rng = np.random.default_rng(21)
        page = rng.integers(15, 200, (600, 1100, 3), dtype=np.uint8)
        corners = np.float32([[300, 160], [499, 160], [499, 439], [300, 439]])
        frame = page[:, :800].copy()
        tracker = BinderTracker(automatic=True)
        self.assertFalse(tracker.update(corners, frame.shape, 0, frame))
        self.assertTrue(tracker.update(corners, frame.shape, 1, frame))
        positions = list(range(25, 201, 25)) + list(range(175, -1, -25))
        for index, offset in enumerate(positions):
            frame = page[:, offset:offset + 800].copy()
            self.assertFalse(tracker.update(None, frame.shape, 1.2 + index * 0.2, frame))
        self.assertFalse(tracker.update(corners, frame.shape, 6, frame))
        self.assertFalse(tracker.update(corners, frame.shape, 7, frame))

    def test_lost_page_motion_requires_space_for_identical_card(self):
        tracker = BinderTracker(automatic=True)
        with patch("tracker._binder_art_hash", return_value=self.first):
            self.assertFalse(self.update(tracker, 0))
            self.assertTrue(self.update(tracker, 1))
            self.assertFalse(self.update(tracker, 2, corners=False))
            self.assertFalse(self.update(tracker, 3, corners=False))
            self.assertFalse(self.update(tracker, 4))
            self.assertFalse(self.update(tracker, 5))
            tracker.arm()
            self.assertFalse(self.update(tracker, 6))
            self.assertTrue(self.update(tracker, 7))


if __name__ == "__main__":
    unittest.main()
