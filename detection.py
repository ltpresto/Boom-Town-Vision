"""Find a card-shaped outline and flatten it into a portrait image.

detect_card asks the outline networks (outline.py) first and the older search for closed edges only when they
are unsure.
"""

import cv2
import numpy as np

import config
import outline


def order_corners(points):
    points = np.asarray(points, dtype=np.float32).reshape(4, 2)
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    points = points[np.argsort(angles)]
    return np.roll(points, -np.argmin(points.sum(axis=1)), axis=0)


def _find_card_corners(edges, minimum_area, enclosed_corners=None, target=None,
                       portrait_only=False):
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        area = cv2.contourArea(contour)
        if area < minimum_area:
            break
        perimeter = cv2.arcLength(contour, True)
        polygon = cv2.approxPolyDP(
            contour, config.CONTOUR_EPSILON_FRACTION * perimeter, True
        )
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue
        corners = order_corners(polygon)
        if target is not None and cv2.pointPolygonTest(corners, target, False) < 0:
            continue
        if enclosed_corners is not None and any(
            cv2.pointPolygonTest(corners, tuple(map(float, point)), False) < 0
            for point in enclosed_corners
        ):
            continue
        sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
        width = (sides[0] + sides[2]) / 2
        height = (sides[1] + sides[3]) / 2
        if min(width, height) <= 0:
            continue
        if portrait_only and width > height:
            continue
        ratio = min(width, height) / max(width, height)
        if abs(ratio - config.CARD_ASPECT_RATIO) <= config.ASPECT_TOLERANCE:
            return corners
    return None


def detect_card(frame, centered=False):
    """The corners of the card in the frame, or None. centered: only a card under the frame's center."""
    found = outline.find_outline(frame)
    if found is not None:
        corners, right = found
        middle = (frame.shape[1] / 2, frame.shape[0] / 2)
        if centered and cv2.pointPolygonTest(corners, middle, False) < 0:
            found = None
        elif right >= config.OUTLINE_MIN_RIGHT:
            return corners
    edges = detect_edges(frame, centered)
    if found is None:
        # A box, a phone or a book has closed edges too: what is inside must look like a card.
        return edges if edges is not None and outline.looks_like_card(frame, edges) else None
    # Unsure: a closed edge that nearly agrees is more exact, anything else isn't trusted.
    if edges is not None:
        size = np.linalg.norm(corners[1] - corners[0])
        if np.linalg.norm(order_corners(edges) - order_corners(corners), axis=1).max() < 0.08 * size:
            return edges
    return corners


def detect_edges(frame, centered=False):
    """The older search: a closed edge in the shape of a card, optionally around the frame center."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, config.CANNY_LOW, config.CANNY_HIGH)
    minimum_area = frame.shape[0] * frame.shape[1] * config.MIN_CARD_AREA_FRACTION
    target = (frame.shape[1] / 2, frame.shape[0] / 2) if centered else None
    corners = _find_card_corners(edges, minimum_area, target=target)
    closed_edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    closed_corners = _find_card_corners(closed_edges, minimum_area, corners, target)
    if corners is None or (closed_corners is not None
                           and cv2.contourArea(closed_corners) > cv2.contourArea(corners)):
        corners = closed_corners
    if centered:
        if corners is None:
            return _find_reduced_card(frame, centered=True)
        sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
        if sides[0] + sides[2] > sides[1] + sides[3]:
            outer = _find_reduced_card(frame, corners, centered=True)
            if outer is not None and cv2.contourArea(outer) > cv2.contourArea(corners):
                return outer
    elif corners is None and frame.shape[1] > config.DETECTION_FALLBACK_WIDTH:
        return _find_reduced_card(frame)
    return corners


def _find_reduced_card(frame, enclosed_corners=None, centered=False):
    height, width = frame.shape[:2]
    if width > config.DETECTION_FALLBACK_WIDTH:
        reduced_width = config.DETECTION_FALLBACK_WIDTH
        reduced_height = max(1, round(height * reduced_width / width))
        frame = cv2.resize(frame, (reduced_width, reduced_height), interpolation=cv2.INTER_AREA)
    scale = np.array([frame.shape[1] / width, frame.shape[0] / height], dtype=np.float32)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    low = config.BINDER_CANNY_LOW if centered else config.CANNY_LOW
    high = config.BINDER_CANNY_HIGH if centered else config.CANNY_HIGH
    edges = cv2.Canny(blurred, low, high)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    minimum_area = frame.shape[0] * frame.shape[1] * config.MIN_CARD_AREA_FRACTION
    enclosed = enclosed_corners * scale if enclosed_corners is not None else None
    target = (frame.shape[1] / 2, frame.shape[0] / 2) if centered else None
    corners = _find_card_corners(edges, minimum_area, enclosed, target, portrait_only=centered)
    return None if corners is None else corners / scale


def expanded_card_corners(frame, corners, margin):
    corners = order_corners(corners)
    center = corners.mean(axis=0)
    expanded = center + (corners - center) * (1 + 2 * margin)
    height, width = frame.shape[:2]
    if (np.any(expanded[:, 0] < 0) or np.any(expanded[:, 0] >= width)
            or np.any(expanded[:, 1] < 0) or np.any(expanded[:, 1] >= height)):
        return None
    return expanded


def flatten_card(frame, corners, scale=1):
    corners = order_corners(corners)
    sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
    if sides[0] + sides[2] > sides[1] + sides[3]:
        corners = np.roll(corners, -1, axis=0)
    width, height = round(config.CARD_WIDTH * scale), round(config.CARD_HEIGHT * scale)
    destination = np.array(
        [
            [0, 0],
            [width - 1, 0],
            [width - 1, height - 1],
            [0, height - 1],
        ],
        dtype=np.float32,
    )
    transform = cv2.getPerspectiveTransform(corners, destination)
    return cv2.warpPerspective(frame, transform, (width, height))
