"""Find face-up cards anywhere on the table and straighten them."""

from dataclasses import dataclass

import cv2
import numpy as np

CARD_WIDTH = 111
CARD_HEIGHT = 172

# All sizes are for a 1600x900 frame.
MIN_AREA = 12000
MAX_AREA = 24000
MIN_ASPECT = 1.25
MAX_ASPECT = 1.8
HUD_TOP = 62


@dataclass
class Detection:
    corners: np.ndarray  # 4x2 float array: top-left, top-right, bottom-right, bottom-left
    center: tuple[float, float]
    angle: float
    area: float


def _order_corners(points: np.ndarray) -> np.ndarray:
    """Order a rectangle so the top-left corner comes first and it is taller than wide."""
    center = points.mean(axis=0)
    order = np.argsort(np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0]))
    points = points[order]
    if np.linalg.norm(points[0] - points[1]) > np.linalg.norm(points[1] - points[2]):
        points = np.roll(points, -1, axis=0)
    # Cards tilt well under 90 degrees, so the top edge is the higher of the two short edges.
    if points[0, 1] + points[1, 1] > points[2, 1] + points[3, 1]:
        points = np.roll(points, 2, axis=0)
    return points


def face_mask(image: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (0, 0, 228), (179, 40, 255))
    # Wide enough to erase the thin white border around blue card backs.
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((11, 11), np.uint8))
    # The printing sits inside the face, so filling outlines removes it without
    # fusing neighbouring cards the way a large closing does.
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(mask)
    cv2.drawContours(filled, contours, -1, 255, cv2.FILLED)
    return filled


def find_cards(image: np.ndarray) -> list[Detection]:
    mask = face_mask(image)
    mask[:HUD_TOP] = 0
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    found = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if not MIN_AREA <= area <= MAX_AREA:
            continue
        rect = cv2.minAreaRect(contour)
        width, height = sorted(rect[1])
        if width == 0 or not MIN_ASPECT <= height / width <= MAX_ASPECT:
            continue
        if area / (width * height) < 0.8:
            continue
        corners = _order_corners(cv2.boxPoints(rect))
        top = corners[1] - corners[0]
        angle = float(np.degrees(np.arctan2(top[1], top[0])))
        found.append(Detection(corners, (rect[0][0], rect[0][1]), angle, area))
    return found


def straighten(image: np.ndarray, detection: Detection) -> np.ndarray:
    target = np.array(
        [[0, 0], [CARD_WIDTH - 1, 0], [CARD_WIDTH - 1, CARD_HEIGHT - 1], [0, CARD_HEIGHT - 1]],
        dtype=np.float32,
    )
    matrix = cv2.getPerspectiveTransform(detection.corners.astype(np.float32), target)
    return cv2.warpPerspective(image, matrix, (CARD_WIDTH, CARD_HEIGHT))
