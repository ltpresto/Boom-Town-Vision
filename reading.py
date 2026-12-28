"""Read a card while the camera picture keeps moving, from the sharpest pictures of the hold."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as NotReady

import cv2
import numpy as np

import config
from detection import flatten_card

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="read-card")


def sharpness(frame, corners):
    card = cv2.resize(flatten_card(frame, corners), (315, 440), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(cv2.cvtColor(card, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var())


class HoldFrames:
    """The last pictures of the card, to read the sharpest instead of whichever came last."""

    def __init__(self, keep=8):
        self.frames = deque(maxlen=keep)

    def clear(self):
        self.frames.clear()

    def add(self, frame, corners, now):
        self.frames.append((now, frame, corners))

    def sharpest(self, corners, since):
        """(frame, its corners) where the card lies as it does now, or None."""
        limit = np.hypot(*self.frames[-1][1].shape[:2]) * config.MAX_MOVEMENT_FRACTION if self.frames else 0
        same = [(frame, found) for now, frame, found in self.frames
                if now >= since and np.max(np.linalg.norm(found - corners, axis=1)) <= limit]
        if len(same) < 2:
            return same[0] if same else None
        return max(same, key=lambda item: sharpness(*item))


class OutlineView:
    """The outline as drawn: steady while the card is, at once elsewhere when the card moves."""

    def __init__(self):
        self.corners = None
        self.seen = float("-inf")

    def update(self, corners, frame_shape, now):
        if corners is None:
            if now - self.seen >= config.MISSING_GRACE_SECONDS:
                self.corners = None
        else:
            self.seen = now
            near = np.hypot(frame_shape[0], frame_shape[1]) * 0.01
            if self.corners is not None and np.max(np.linalg.norm(corners - self.corners, axis=1)) < near:
                corners = self.corners * 0.6 + corners * 0.4
            self.corners = corners
        return self.corners


def while_running(job, keep_alive):
    """Run job beside the camera loop and return its result. keep_alive() draws one more camera picture."""
    future = _worker.submit(job)
    while True:
        try:
            return future.result(timeout=0.02)
        except NotReady:
            if future.done():
                raise
            keep_alive()


def sure_enough(matches):
    """Whether these matches would be added without asking."""
    if not matches:
        return False
    margin = matches[0][1] - matches[1][1] if len(matches) > 1 else 1.0
    return matches[0][1] > config.AUTO_LOG_CONFIDENCE and margin >= config.AUTO_LOG_MIN_MARGIN


def better(first, second):
    """The more certain of two readings of the same card."""
    if not first or not second:
        return second or first
    if sure_enough(first[0]) != sure_enough(second[0]):
        return first if sure_enough(first[0]) else second
    return second if second[0] and (not first[0] or second[0][0][1] > first[0][0][1]) else first
