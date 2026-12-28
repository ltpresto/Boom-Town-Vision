"""Gate captures on a steady hold and rearm after the card leaves."""

import numpy as np
import cv2
import imagehash
from PIL import Image

import config
from detection import flatten_card


class SteadyTracker:
    """One capture per card: again after the card leaves, or when another card is laid on top of it."""

    def __init__(self):
        self.anchor = None
        self.steady_since = None
        self.captured = False
        self.missing_since = None
        self.last_hash = None
        self.candidate_hash = None
        self.looks = 0  # how often this card was looked at
        self.not_before = float("-inf")
        self.on_top = False  # the last capture was a card laid over the one before

    def reset_steady(self):
        """Restart the steady-hold timer, e.g. after a menu paused the camera."""
        if not self.captured:
            self.anchor = None
            self.steady_since = None
            self.missing_since = None

    @property
    def holding(self):
        """Whether the card in view was already looked at."""
        return self.captured or self.looks > 0

    def look_again(self, now):
        """The card couldn't be read: capture it once more after LOOK_AGAIN_SECONDS, if it is still there."""
        self.captured = False
        self.anchor = None
        self.steady_since = None
        self.not_before = now + config.LOOK_AGAIN_SECONDS

    def _capture(self, corners, frame):
        self.captured = True
        self.anchor = None
        self.steady_since = None
        self.candidate_hash = None
        self.last_hash = None if frame is None else _binder_art_hash(frame, corners)
        self.looks += 1
        return True

    def _another_card(self, corners, frame_shape, now, frame, allow_capture):
        """True once a card with other artwork lies steady where the captured one was."""
        if frame is None or self.last_hash is None:
            return False
        current = _binder_art_hash(frame, corners)
        if current - self.last_hash < config.BINDER_CHANGE_HASH_DISTANCE:
            self.anchor = None
            return False
        diagonal = np.hypot(frame_shape[0], frame_shape[1])
        if (self.anchor is None or current - self.candidate_hash > config.BINDER_STEADY_HASH_DISTANCE
                or np.max(np.linalg.norm(corners - self.anchor, axis=1))
                > diagonal * config.MAX_MOVEMENT_FRACTION):
            self.anchor, self.candidate_hash, self.steady_since = corners.copy(), current, now
            return False
        if not allow_capture or now - self.steady_since < config.STEADY_SECONDS:
            return False
        self.looks = 0
        self.on_top = True
        return self._capture(corners, frame)

    def update(self, corners, frame_shape, now, frame=None, allow_capture=True):
        """Return True once per steady hold. With the frame, also when another card is laid on top."""
        if corners is None:
            if self.missing_since is None:
                self.missing_since = now
            missing = now - self.missing_since
            if missing >= config.MISSING_GRACE_SECONDS:
                self.anchor = None
                self.steady_since = None
            if missing >= config.REMOVAL_SECONDS:
                self.captured = False
                self.last_hash = None
                self.looks = 0
                self.on_top = False
                self.not_before = float("-inf")
            return False

        self.missing_since = None
        if self.captured:
            return self._another_card(corners, frame_shape, now, frame, allow_capture)

        diagonal = np.hypot(frame_shape[0], frame_shape[1])
        if self.anchor is None or np.max(
            np.linalg.norm(corners - self.anchor, axis=1)
        ) > diagonal * config.MAX_MOVEMENT_FRACTION:
            self.anchor = corners.copy()
            self.steady_since = now
            return False

        if (allow_capture and now >= self.not_before
                and now - self.steady_since >= config.STEADY_SECONDS):
            return self._capture(corners, frame)
        return False


def art_hash(card):
    """What the artwork of a flattened card looks like."""
    height, width = card.shape[:2]
    art = card[int(height * 0.13):int(height * 0.55),
               int(width * 0.08):int(width * 0.92)]
    return imagehash.phash(Image.fromarray(cv2.cvtColor(art, cv2.COLOR_BGR2RGB)))


def _binder_art_hash(frame, corners):
    return art_hash(flatten_card(frame, corners))


class BinderPageMotion:
    """Track the original card's position as the binder moves under the camera."""

    def __init__(self, frame, corners):
        self.previous = self._gray(frame)
        scale = np.array([self.previous.shape[1] / frame.shape[1],
                          self.previous.shape[0] / frame.shape[0]], dtype=np.float32)
        self.corners = corners * scale
        self.offset = np.zeros(2, dtype=np.float32)
        self.valid = True

    @staticmethod
    def _gray(frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if gray.shape[1] > 640:
            height = max(1, round(gray.shape[0] * 640 / gray.shape[1]))
            gray = cv2.resize(gray, (640, height), interpolation=cv2.INTER_AREA)
        return gray

    def update(self, frame):
        if not self.valid:
            return
        current = self._gray(frame)
        if current.shape != self.previous.shape:
            self.valid = False
            return
        mask = np.full(self.previous.shape, 255, dtype=np.uint8)
        old_card = np.rint(self.corners + self.offset).astype(np.int32)
        cv2.fillConvexPoly(mask, old_card, 0)
        points = cv2.goodFeaturesToTrack(
            self.previous, maxCorners=150, qualityLevel=0.01, minDistance=7,
            mask=mask, blockSize=7,
        )
        if points is None or len(points) < 8:
            self.valid = False
            return
        forward, status, error = cv2.calcOpticalFlowPyrLK(
            self.previous, current, points, None, winSize=(31, 31), maxLevel=3
        )
        if forward is None or status is None or error is None:
            self.valid = False
            return
        backward, back_status, _ = cv2.calcOpticalFlowPyrLK(
            current, self.previous, forward, None, winSize=(31, 31), maxLevel=3
        )
        if backward is None or back_status is None:
            self.valid = False
            return
        original = points.reshape(-1, 2)
        moved = forward.reshape(-1, 2)
        good = ((status.ravel() == 1) & (back_status.ravel() == 1)
                & (error.ravel() < 25)
                & (np.linalg.norm(backward.reshape(-1, 2) - original, axis=1) < 1.5))
        displacements = moved[good] - original[good]
        if len(displacements) < 8:
            self.valid = False
            return
        median = np.median(displacements, axis=0)
        inliers = np.linalg.norm(displacements - median, axis=1) < 2
        if np.count_nonzero(inliers) < 8 or np.mean(inliers) < 0.6:
            self.valid = False
            return
        step = np.median(displacements[inliers], axis=0)
        if np.linalg.norm(step) > min(current.shape) * 0.25:
            self.valid = False
            return
        self.offset += step
        self.previous = current

    def moved_to_another_card(self):
        if not self.valid:
            return False
        horizontal = self.corners[1] - self.corners[0]
        vertical = self.corners[3] - self.corners[0]
        width = np.linalg.norm(horizontal)
        height = np.linalg.norm(vertical)
        if width == 0 or height == 0:
            return False
        across = abs(np.dot(self.offset, horizontal)) / width ** 2
        down = abs(np.dot(self.offset, vertical)) / height ** 2
        if max(across, down) < config.BINDER_PAGE_MOVE_FRACTION:
            return False
        center = self.corners.mean(axis=0)
        old_card = center + (self.corners - center) * 1.1 + self.offset
        target = (self.previous.shape[1] / 2, self.previous.shape[0] / 2)
        return cv2.pointPolygonTest(old_card, target, False) < 0


class BinderTracker:
    """Track a centered card; automatic advance compares artwork and page motion."""

    def __init__(self, automatic, armed=True):
        self.automatic = automatic
        self.armed = armed if automatic else False
        self.captured = False
        self.anchor = None
        self.steady_since = None
        self.missing_since = None
        self.last_hash = None
        self.candidate_hash = None
        self.page_motion = None

    @property
    def holding(self):
        return self.captured

    def arm(self):
        self.armed = True
        self.captured = False
        self.anchor = None
        self.steady_since = None
        self.missing_since = None
        self.last_hash = None
        self.candidate_hash = None
        self.page_motion = None

    def reset_steady(self):
        """Restart the steady-hold timer, e.g. after a menu paused the camera."""
        if not self.captured:
            self.anchor = None
            self.steady_since = None
            self.missing_since = None

    def update(self, corners, frame_shape, now, frame, allow_capture=True):
        if self.page_motion is not None:
            self.page_motion.update(frame)
        if corners is None:
            self.anchor = None
            self.steady_since = None
            self.candidate_hash = None
            if self.missing_since is None:
                self.missing_since = now
            if now - self.missing_since >= config.REMOVAL_SECONDS:
                self.captured = False
            return False

        self.missing_since = None
        if not self.armed:
            if (self.captured and self.last_hash is not None
                    and _binder_art_hash(frame, corners) - self.last_hash
                    >= config.BINDER_CHANGE_HASH_DISTANCE):
                self.captured = False
            return False

        current_hash = _binder_art_hash(frame, corners)
        if self.last_hash is not None:
            same_art = current_hash - self.last_hash < config.BINDER_CHANGE_HASH_DISTANCE
            moved = self.page_motion is not None and self.page_motion.moved_to_another_card()
            if same_art and not moved:
                self.anchor = None
                self.steady_since = None
                self.candidate_hash = None
                return False
            self.captured = False

        diagonal = np.hypot(frame_shape[0], frame_shape[1])
        if (self.anchor is None
                or np.max(np.linalg.norm(corners - self.anchor, axis=1))
                > diagonal * config.MAX_MOVEMENT_FRACTION
                or current_hash - self.candidate_hash > config.BINDER_STEADY_HASH_DISTANCE):
            self.anchor = corners.copy()
            self.candidate_hash = current_hash
            self.steady_since = now
            return False

        if allow_capture and now - self.steady_since >= config.STEADY_SECONDS:
            self.last_hash = current_hash
            self.page_motion = BinderPageMotion(frame, corners) if self.automatic else None
            self.captured = True
            self.anchor = None
            self.steady_since = None
            self.candidate_hash = None
            if not self.automatic:
                self.armed = False
            return True
        return False
