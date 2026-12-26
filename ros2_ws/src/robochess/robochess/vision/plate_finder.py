"""Find the two clear petri-dish plates beside the board (graveyard + spare-queen plate).

They are big circles on the table, possibly cut off by the image edge, so a Hough circle fit is used.
The search covers the whole photo except the board itself, so the plates can sit on any side.
Robot XY comes from the same pixel->robot homography as the board."""
from __future__ import annotations

import cv2
import numpy as np

PLATE_R_MM = (54.0, 64.0)          # a 90 mm petri dish with its rim measures ~58 mm in radius
PAD = 420                          # border added so a plate whose centre is outside the photo can still be found


def find_plates(image_bgr: np.ndarray, H_px_to_robot: np.ndarray, board_px: np.ndarray,
                square_px: float, mm_per_px: float):
    """[(x_mm, y_mm, radius_mm), ...] for every plate-sized circle outside the board (strongest first)."""
    g = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    hull = cv2.convexHull(board_px.astype(np.float32)).astype(np.int32)
    keep_out = np.zeros_like(g)
    cv2.fillConvexPoly(keep_out, hull, 255)
    keep_out = cv2.dilate(keep_out, np.ones((int(square_px * 1.2),) * 2, np.uint8))     # board frame + border
    g = g.copy()
    g[keep_out > 0] = int(np.median(g))                                                 # no circles on the board
    g = cv2.copyMakeBorder(g, PAD, PAD, PAD, PAD, cv2.BORDER_CONSTANT, value=int(np.median(g)))
    g = cv2.GaussianBlur(g, (9, 9), 2)
    rmin, rmax = (int(r / mm_per_px) for r in PLATE_R_MM)
    cs = cv2.HoughCircles(g, cv2.HOUGH_GRADIENT, dp=2, minDist=int(rmin * 1.6),
                          param1=80, param2=40, minRadius=rmin, maxRadius=rmax)
    if cs is None:
        return []
    out = []
    for x, y, r in cs[0][:4]:                                   # accumulator order = strongest first
        x, y = x - PAD, y - PAD
        q = H_px_to_robot @ np.array([x, y, 1.0])
        out.append((float(q[0] / q[2]), float(q[1] / q[2]), float(r * mm_per_px)))
    return out
