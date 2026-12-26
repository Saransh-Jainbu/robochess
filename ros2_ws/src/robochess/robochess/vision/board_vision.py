"""Board vision from a fixed camera: warp, per-square change scores, motion gating.

Pipeline (all OpenCV / NumPy, no ML needed):
  1. BoardWarp maps the 4 outer board corners in the camera image (a1, h1, h8, a8)
     to a square top-down image, so every square is a fixed 80x80 cell.
  2. MotionGate watches frame-to-frame differences: a hand or the arm over the board
     = motion. "Stable" = no motion for `settle_s` seconds, i.e. the move is finished.
  3. change_scores(ref, cur) says how much each square changed between two stable
     frames; core.move_detection.match_move_from_changes turns that into a legal move.
"""
from __future__ import annotations

import time

import chess
import cv2
import numpy as np

WARP = 640                 # top-down board image size (px)
SQ = WARP // 8             # 80 px per square


def square_box(sq: int, margin: float = 0.16) -> tuple[int, int, int, int]:
    """Pixel box (x0, y0, x1, y1) of a square in the warped image, shrunk by `margin`
    so neighbouring pieces leaning into the cell don't count. White is at the bottom."""
    f, r = chess.square_file(sq), chess.square_rank(sq)
    x0, y0 = f * SQ, (7 - r) * SQ
    m = int(SQ * margin)
    return x0 + m, y0 + m, x0 + SQ - m, y0 + SQ - m


class BoardWarp:
    """Homography between the camera image and the top-down board."""

    def __init__(self, corners):
        """corners: image (x, y) of the OUTER corners of a1, h1, h8, a8, in that order."""
        if len(corners) != 4:
            raise ValueError("need 4 corners: a1, h1, h8, a8")
        self.corners = np.float32(corners)
        dst = np.float32([[0, WARP], [WARP, WARP], [WARP, 0], [0, 0]])
        self.H = cv2.getPerspectiveTransform(self.corners, dst)
        self.Hinv = np.linalg.inv(self.H)

    def warp(self, frame: np.ndarray) -> np.ndarray:
        return cv2.warpPerspective(frame, self.H, (WARP, WARP), flags=cv2.INTER_LINEAR)

    def to_image(self, pts) -> np.ndarray:
        """Board pixel coords (in the warped image) -> camera image coords."""
        p = np.float32(pts).reshape(-1, 1, 2)
        return cv2.perspectiveTransform(p, self.Hinv).reshape(-1, 2)

    def square_polygon(self, sq: int) -> np.ndarray:
        f, r = chess.square_file(sq), chess.square_rank(sq)
        x0, y0 = f * SQ, (7 - r) * SQ
        return self.to_image([[x0, y0], [x0 + SQ, y0], [x0 + SQ, y0 + SQ], [x0, y0 + SQ]]).astype(np.int32)

    def square_center(self, sq: int) -> tuple[int, int]:
        f, r = chess.square_file(sq), chess.square_rank(sq)
        x, y = self.to_image([[f * SQ + SQ / 2, (7 - r) * SQ + SQ / 2]])[0]
        return int(x), int(y)


def _prep(warped: np.ndarray) -> np.ndarray:
    blur = cv2.GaussianBlur(warped, (5, 5), 0)
    return cv2.cvtColor(blur, cv2.COLOR_BGR2LAB).astype(np.int16)


def change_scores(ref: np.ndarray, cur: np.ndarray, pixel_thresh: int = 30) -> np.ndarray:
    """Fraction of changed pixels per square (index = python-chess square), 0..1.

    Lightness is down-weighted so slow lighting drift and shadows matter less than
    real colour/shape changes; a global offset (e.g. a cloud) is removed via the median.
    """
    a, b = _prep(ref), _prep(cur)
    d = np.abs(a - b)
    dist = 0.5 * d[..., 0] + d[..., 1] + d[..., 2]
    mask = dist > pixel_thresh
    scores = np.zeros(64, dtype=np.float32)
    for sq in chess.SQUARES:
        x0, y0, x1, y1 = square_box(sq)
        scores[sq] = mask[y0:y1, x0:x1].mean()
    scores = np.clip(scores - np.median(scores), 0.0, 1.0)
    return scores


class MotionGate:
    """Decides when the board is still (hand / arm gone)."""

    def __init__(self, settle_s: float = 1.0, pixel_thresh: int = 18, motion_frac: float = 0.004):
        self.settle_s = settle_s
        self.pixel_thresh = pixel_thresh
        self.motion_frac = motion_frac
        self._prev = None
        self.still_since: float | None = None
        self.motion = 0.0

    def update(self, warped: np.ndarray, now: float | None = None) -> bool:
        """Feed a warped frame; returns True when the board has been still long enough."""
        now = time.monotonic() if now is None else now
        small = cv2.cvtColor(cv2.resize(warped, (160, 160), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        small = cv2.GaussianBlur(small, (5, 5), 0)
        if self._prev is not None:
            self.motion = float((cv2.absdiff(small, self._prev) > self.pixel_thresh).mean())
        self._prev = small
        if self.motion > self.motion_frac:
            self.still_since = None
        elif self.still_since is None:
            self.still_since = now
        return self.still_since is not None and now - self.still_since >= self.settle_s

    @property
    def moving(self) -> bool:
        return self.still_since is None
