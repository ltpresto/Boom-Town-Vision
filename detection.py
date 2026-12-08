"""Find a card-shaped outline and flatten it into a portrait image."""

import cv2
import numpy as np

import config


def order_corners(points):
    points = np.asarray(points, dtype=np.float32).reshape(4, 2)
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    points = points[np.argsort(angles)]
    return np.roll(points, -np.argmin(points.sum(axis=1)), axis=0)


def detect_card(frame):
    """Return the largest plausible card quadrilateral, or None."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, config.CANNY_LOW, config.CANNY_HIGH)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    minimum_area = frame.shape[0] * frame.shape[1] * config.MIN_CARD_AREA_FRACTION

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
        sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
        width = (sides[0] + sides[2]) / 2
        height = (sides[1] + sides[3]) / 2
        if min(width, height) <= 0:
            continue
        ratio = min(width, height) / max(width, height)
        if abs(ratio - config.CARD_ASPECT_RATIO) <= config.ASPECT_TOLERANCE:
            return corners
    return None


def flatten_card(frame, corners):
    corners = order_corners(corners)
    sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
    if sides[0] + sides[2] > sides[1] + sides[3]:
        corners = np.roll(corners, -1, axis=0)
    destination = np.array(
        [
            [0, 0],
            [config.CARD_WIDTH - 1, 0],
            [config.CARD_WIDTH - 1, config.CARD_HEIGHT - 1],
            [0, config.CARD_HEIGHT - 1],
        ],
        dtype=np.float32,
    )
    transform = cv2.getPerspectiveTransform(corners, destination)
    return cv2.warpPerspective(
        frame, transform, (config.CARD_WIDTH, config.CARD_HEIGHT)
    )
