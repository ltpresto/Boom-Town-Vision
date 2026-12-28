"""Find the card in the picture with two small neural networks.

The first looks at the whole picture and says whether there is a card and roughly where its corners are. The
second looks at the card up close, twice, and places the corners exactly, so fingers, sleeves, glare, a dark table
or a pile of other cards underneath don't pull the outline away. Both run on the processor through OpenCV and
were trained only on made-up scenes (tools/outline/). Nothing is downloaded or sent.
"""

import cv2
import numpy as np

import config

# The whole picture is looked at in this size, the card in CLOSE_SIZE with this margin around it.
WORK_WIDTH = 960
FAR_SIZE = (256, 144)
CLOSE_SIZE = (144, 200)
CLOSE_MARGIN = 0.15

_networks = None


def _load():
    global _networks
    if _networks is None:
        try:
            _networks = [cv2.dnn.readNetFromONNX(np.fromfile(str(config.MODEL_DIR / name), dtype=np.uint8))
                         for name in ("outline-far.onnx", "outline-close.onnx")]
        except (OSError, cv2.error) as error:
            raise RuntimeError(f"The card outline model could not be loaded: {error}") from error
    return _networks


def _run(network, image, outputs):
    network.setInput(cv2.dnn.blobFromImage(image, 1 / 255, mean=(127.5, 127.5, 127.5)))
    return network.forward(outputs)


def _sigmoid(value):
    return 1 / (1 + np.exp(-float(value)))


def _centres(maps):
    """The middle of each corner's heat map, as fractions of the picture."""
    count, height, width = maps.shape
    weights = np.exp(maps.reshape(count, -1) - maps.reshape(count, -1).max(axis=1, keepdims=True))
    weights = (weights / weights.sum(axis=1, keepdims=True)).reshape(count, height, width)
    x = weights.sum(axis=1) @ ((np.arange(width) + 0.5) / width)
    y = weights.sum(axis=2) @ ((np.arange(height) + 0.5) / height)
    return np.stack((x, y), axis=1)


def _portrait(corners):
    sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
    return np.roll(corners, -1, axis=0) if sides[0] + sides[2] > sides[1] + sides[3] else corners


def refine(small, corners):
    """(corners placed exactly, how sure it is a card, how sure the corners are right) from a rough outline."""
    low = CLOSE_MARGIN / (1 + 2 * CLOSE_MARGIN)
    frame = np.float32([[low, low], [1 - low, low], [1 - low, 1 - low], [low, 1 - low]]) * np.float32(CLOSE_SIZE)
    transform = cv2.getPerspectiveTransform(np.float32(_portrait(corners)), frame)
    if abs(np.linalg.det(transform)) < 1e-9:
        return None
    close = cv2.warpPerspective(small, transform, CLOSE_SIZE, flags=cv2.INTER_LINEAR)
    placed, sure = _run(_load()[1], close, ["corners", "sure"])
    points = placed.reshape(1, 4, 2).astype(np.float32) * np.float32(CLOSE_SIZE)
    back = cv2.perspectiveTransform(points, np.linalg.inv(transform))[0]
    return back, _sigmoid(sure[0, 0]), _sigmoid(sure[0, 1])


def _is_card_shaped(corners, frame_shape):
    if not np.isfinite(corners).all() or not cv2.isContourConvex(np.float32(corners).reshape(-1, 1, 2)):
        return False
    height, width = frame_shape[:2]
    if cv2.contourArea(np.float32(corners)) < config.MIN_CARD_AREA_FRACTION * height * width:
        return False
    slack = 0.02 * height
    if (corners < -slack).any() or (corners > [width + slack, height + slack]).any():
        return False
    sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
    across, down = sides[0] + sides[2], sides[1] + sides[3]
    return abs(min(across, down) / max(across, down) - config.CARD_ASPECT_RATIO) <= config.ASPECT_TOLERANCE


def _small(frame):
    """(the frame in working size, its scale)"""
    scale = min(1, WORK_WIDTH / frame.shape[1])
    if scale == 1:
        return frame, 1
    return cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), scale


def looks_like_card(frame, corners):
    """Whether an outline found another way has a card inside."""
    small, scale = _small(frame)
    left, top, width, height = cv2.boundingRect(np.float32(corners * scale))
    inside = small[top + height // 5:top + height - height // 5, left + width // 5:left + width - width // 5]
    if inside.size == 0 or cv2.cvtColor(inside, cv2.COLOR_BGR2GRAY).std() < 8:
        return False  # one plain colour: a box or an empty sleeve
    result = refine(small, corners * scale)
    return result is not None and result[1] >= config.OUTLINE_MIN_CARD


def find_outline(frame):
    """(corners in the frame, how sure the corners are right, 0 to 1), or None when there is no card."""
    height, width = frame.shape[:2]
    small, scale = _small(frame)
    size = np.array([small.shape[1], small.shape[0]], dtype=np.float32)
    # The network knows 16:9 pictures; others (4:3 webcams) are filled up at the sides or below.
    fill_x = max(0, round(size[1] * 16 / 9) - int(size[0]))
    fill_y = max(0, round(size[0] * 9 / 16) - int(size[1]))
    whole = cv2.copyMakeBorder(small, 0, fill_y, fill_x // 2, fill_x - fill_x // 2, cv2.BORDER_CONSTANT,
                               value=(110, 110, 110)) if fill_x > 8 or fill_y > 8 else small
    offset = np.array([fill_x // 2 if whole is not small else 0, 0], dtype=np.float32)
    maps, present = _run(_load()[0], cv2.resize(whole, FAR_SIZE, interpolation=cv2.INTER_AREA), ["maps", "present"])
    if _sigmoid(present[0, 0]) < config.OUTLINE_MIN_PRESENT:
        return None
    corners = _centres(maps[0]) * [whole.shape[1], whole.shape[0]] - offset
    is_card = right = 0.0
    for _ in range(config.OUTLINE_LOOKS):
        result = refine(small, corners)
        if result is None:
            return None
        corners, is_card, right = result
        if is_card < config.OUTLINE_MIN_CARD:
            return None
    if not _is_card_shaped(corners, small.shape):
        return None
    limit = [width - 1, height - 1]
    return np.clip(corners / np.float32(scale), 0, limit).astype(np.float32), right
