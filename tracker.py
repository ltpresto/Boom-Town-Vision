"""Gate captures on a steady hold and rearm after the card leaves."""

import numpy as np
import cv2
import imagehash
from PIL import Image

import config
from detection import flatten_card


class SteadyTracker:
    def __init__(self):
        self.anchor = None
        self.steady_since = None
        self.captured = False
        self.missing_since = None

    def update(self, corners, frame_shape, now):
        """Return True once per steady hold, until the card leaves."""
        if corners is None:
            self.anchor = None
            self.steady_since = None
            if self.missing_since is None:
                self.missing_since = now
            if now - self.missing_since >= config.REMOVAL_SECONDS:
                self.captured = False
            return False

        self.missing_since = None
        if self.captured:
            return False

        diagonal = np.hypot(frame_shape[0], frame_shape[1])
        if self.anchor is None or np.max(
            np.linalg.norm(corners - self.anchor, axis=1)
        ) > diagonal * config.MAX_MOVEMENT_FRACTION:
            self.anchor = corners.copy()
            self.steady_since = now
            return False

        if now - self.steady_since >= config.STEADY_SECONDS:
            self.captured = True
            return True
        return False


def _binder_art_hash(frame, corners):
    card = flatten_card(frame, corners)
    height, width = card.shape[:2]
    art = card[int(height * 0.13):int(height * 0.55),
               int(width * 0.08):int(width * 0.92)]
    return imagehash.phash(Image.fromarray(cv2.cvtColor(art, cv2.COLOR_BGR2RGB)))


class BinderTracker:
    """Track a centered card; automatic advance compares steady artwork."""

    def __init__(self, automatic, armed=True):
        self.automatic = automatic
        self.armed = armed if automatic else False
        self.captured = False
        self.anchor = None
        self.steady_since = None
        self.missing_since = None
        self.last_hash = None
        self.candidate_hash = None

    def arm(self):
        self.armed = True
        self.captured = False
        self.anchor = None
        self.steady_since = None
        self.missing_since = None
        self.last_hash = None
        self.candidate_hash = None

    def update(self, corners, frame_shape, now, frame, allow_capture=True):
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
            if current_hash - self.last_hash < config.BINDER_CHANGE_HASH_DISTANCE:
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
            self.captured = True
            self.anchor = None
            self.steady_since = None
            self.candidate_hash = None
            if not self.automatic:
                self.armed = False
            return True
        return False
