"""Gate captures on a steady hold and rearm after the card leaves."""

import numpy as np

import config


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
