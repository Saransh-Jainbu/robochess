"""Find the chessboard in a top-down photo and say where every square is (classic OpenCV, no learning).

Steps
  1. Rough pose: the board (white squares + light border) is the biggest bright blob on the dark table.
  2. Grid: detect the saddle points where four squares meet, fit a lattice (homography) to them with
     iterative rounding, so a few missing/extra points (pieces!) don't matter.
  3. Absolute position: the playing area is centred in the bright blob, which fixes which lattice
     point is which (the middle empty ranks always give plenty of corners).
  4. Orientation: the White side is the side with the cream-coloured pieces; a1 is the dark corner
     on White's left. So the board may lie at any angle / rotated 180 deg.

Returns `BoardFit` with `square_centres_px[(file, rank)]` for all 64 squares (file/rank 0..7, a1 = (0, 0)).
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


class BoardNotFound(RuntimeError):
    pass


@dataclass
class BoardFit:
    H_corner_to_px: np.ndarray         # lattice (seam-corrected) coordinates -> pixels
    M_board_to_corner: np.ndarray      # (file, rank, 1) -> lattice coordinates (3x3, affine)
    seam_axis: int                     # lattice axis (0 = u, 1 = v) the folding seam is perpendicular to
    seam_gap: float                    # extra distance at the seam, in squares (0 for a flat board)
    square_px: float                   # mean square size in pixels
    white_side: str                    # "top" | "bottom" | "left" | "right" (as seen in the image)
    n_corners: int                     # lattice points used
    rms_px: float                      # fit residual of those points

    def centre_px(self, file: int, rank: int) -> np.ndarray:
        uv = (self.M_board_to_corner @ np.array([file, rank, 1.0]))[:2].copy()
        if uv[self.seam_axis] > 4.0:
            uv[self.seam_axis] += self.seam_gap
        p = cv2.perspectiveTransform(np.float32([[uv]]), self.H_corner_to_px)
        return p[0, 0]

    def centres_px(self) -> np.ndarray:
        """(8, 8, 2) array indexed [file][rank]."""
        return np.array([[self.centre_px(f, r) for r in range(8)] for f in range(8)])


# ---------------------------------------------------------------- step 1: rough pose
def _bright_blob(gray: np.ndarray):
    blur = cv2.GaussianBlur(gray, (0, 0), 6)
    _, mask = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((61, 61), np.uint8))   # fill black squares/pieces
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        raise BoardNotFound("no bright board-like area in the photo")
    c = max(contours, key=cv2.contourArea)
    if cv2.contourArea(c) < 0.08 * gray.shape[0] * gray.shape[1]:
        raise BoardNotFound("the bright area is too small to be the board")
    return cv2.minAreaRect(c)                                                    # ((cx, cy), (w, h), angle)


# ---------------------------------------------------------------- step 2: lattice of corners
def _corner_candidates(gray: np.ndarray) -> np.ndarray:
    small = cv2.GaussianBlur(gray, (0, 0), 2.0)
    pts = cv2.goodFeaturesToTrack(small, maxCorners=900, qualityLevel=0.02, minDistance=40, blockSize=9)
    if pts is None:
        raise BoardNotFound("no corners found")
    pts = pts.reshape(-1, 1, 2).astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 40, 0.01)
    cv2.cornerSubPix(small, pts, (21, 21), (-1, -1), crit)
    return pts.reshape(-1, 2)


def _is_saddle(gray: np.ndarray, p, r: int) -> bool:
    """A real board corner has 4 quadrants alternating light / dark around it."""
    x, y = int(round(p[0])), int(round(p[1]))
    h, w = gray.shape
    if x - 2 * r < 0 or y - 2 * r < 0 or x + 2 * r >= w or y + 2 * r >= h:
        return False
    q = [gray[y - 2 * r:y - r // 3, x - 2 * r:x - r // 3].mean(), gray[y - 2 * r:y - r // 3, x + r // 3:x + 2 * r].mean(),
         gray[y + r // 3:y + 2 * r, x + r // 3:x + 2 * r].mean(), gray[y + r // 3:y + 2 * r, x - 2 * r:x - r // 3].mean()]
    a, b = (q[0] + q[2]) / 2, (q[1] + q[3]) / 2
    return abs(a - b) > 60 and abs(q[0] - q[2]) < 70 and abs(q[1] - q[3]) < 70


def _fit_lattice(cands: np.ndarray, rect) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Assign integer lattice indices to the corner candidates; returns (H lattice->px, idx, pts)."""
    (cx, cy), (rw, rh), ang = rect
    th = np.deg2rad(ang)
    ux, uy = np.array([np.cos(th), np.sin(th)]), np.array([-np.sin(th), np.cos(th)])
    # square size: first guess from the board outline (8 squares + borders), refined from the distances
    # between candidate corners that lie along the board axes near that guess
    guess = min(rw, rh) / 8.8
    vec = (cands[None] - cands[:, None]).reshape(-1, 2)
    dist = np.linalg.norm(vec, axis=1)
    a = (np.degrees(np.arctan2(vec @ uy, vec @ ux)) + 45) % 90 - 45             # angle off the nearest board axis
    sel = (dist > 0.75 * guess) & (dist < 1.3 * guess) & (np.abs(a) < 10)
    if sel.sum() < 20:
        raise BoardNotFound("can't measure the square size")
    hist, edges = np.histogram(dist[sel], bins=np.arange(0.75 * guess, 1.3 * guess, 2.0))
    hist = np.convolve(hist, np.ones(3), mode="same")
    peak = edges[np.argmax(hist)] + 1.0
    s = float(np.median(dist[sel][np.abs(dist[sel] - peak) < 6]))
    # lattice index of every candidate relative to the blob centre, using the rect axes
    rel = cands - np.array([cx, cy])
    idx = np.stack([rel @ ux, rel @ uy], axis=1) / s
    # the blob centre is only roughly a lattice point: remove the common fractional offset (circular median)
    for k in range(2):
        ang = 2 * np.pi * (idx[:, k] % 1.0)
        idx[:, k] -= np.arctan2(np.median(np.sin(ang)), np.median(np.cos(ang))) / (2 * np.pi)
    H = None
    for _ in range(6):                                                           # refine: fit, reproject, re-round
        near = np.abs(idx - np.round(idx)).max(axis=1) < 0.28
        src = np.round(idx[near]).astype(np.float32)
        if len(src) < 12:
            raise BoardNotFound("too few grid corners lined up")
        H, inl = cv2.findHomography(src, cands[near].astype(np.float32), cv2.RANSAC, 6.0)
        if H is None:
            raise BoardNotFound("lattice fit failed")
        back = cv2.perspectiveTransform(cands.reshape(-1, 1, 2).astype(np.float32), np.linalg.inv(H)).reshape(-1, 2)
        idx = back
    near = np.abs(idx - np.round(idx)).max(axis=1) < 0.2
    return H, np.round(idx[near]).astype(int), cands[near]


# ---------------------------------------------------------------- steps 3-4
def find_board(image_bgr: np.ndarray) -> BoardFit:
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    rect = _bright_blob(gray)
    cands = _corner_candidates(gray)
    H0, idx0, pts0 = _fit_lattice(cands, rect)
    s0 = float(np.sqrt(abs(np.linalg.det(H0[:2, :2]))))
    keep = np.array([_is_saddle(gray, p, int(s0 * 0.35)) for p in pts0])
    if keep.sum() < 12:
        raise BoardNotFound("too few real board corners (is the board in view?)")
    idx, pts = idx0[keep], pts0[keep]
    # refit on the verified corners only
    H, _ = cv2.findHomography(idx.astype(np.float32), pts.astype(np.float32), cv2.RANSAC, 4.0)

    # absolute position: the 7x7 interior corners must be centred on the bright blob
    (cx, cy), _, _ = rect
    best = None
    for di in range(-8, 9):
        for dj in range(-8, 9):
            # interior corner (i, j) = 1..7 in board coords => lattice offset (di, dj) shifts the labelling
            c = cv2.perspectiveTransform(np.float32([[[4 + di, 4 + dj]]]), H)[0, 0]
            e = np.hypot(c[0] - cx, c[1] - cy)
            inside = ((idx[:, 0] - di >= 1) & (idx[:, 0] - di <= 7) & (idx[:, 1] - dj >= 1) & (idx[:, 1] - dj <= 7)).mean()
            # all verified corners must lie on the 7x7 interior grid: this alone fixes the offset when the
            # detected corners span the board; the outline centre only breaks ties (it can be skewed by
            # things touching the board, e.g. the dice-like discs beside it)
            score = e + (1 - inside) * 40 * s0
            if best is None or score < best[0]:
                best = (score, di, dj, e)
    _, di, dj, centre_err = best
    on_grid = ((idx[:, 0] - di >= 1) & (idx[:, 0] - di <= 7) & (idx[:, 1] - dj >= 1) & (idx[:, 1] - dj <= 7)).mean()
    if on_grid < 0.95:
        raise BoardNotFound("couldn't place the 8x8 grid on the board outline")
    # lattice index (i, j) here == board corner coord (i - di, j - dj)
    uv = (idx - np.array([di, dj])).astype(np.float64)
    seam_axis, seam_gap, H_corner, rms = _fit_with_seam(uv, pts.astype(np.float64))
    white_side = _white_side(image_bgr, H_corner)
    M = _orient(white_side)
    return BoardFit(H_corner_to_px=H_corner, M_board_to_corner=M, seam_axis=seam_axis, seam_gap=seam_gap,
                    square_px=float(np.sqrt(abs(np.linalg.det(H_corner[:2, :2])))), white_side=white_side,
                    n_corners=len(uv), rms_px=rms)


def _fit_with_seam(uv: np.ndarray, px: np.ndarray):
    """Fit corner coords -> pixels allowing a folding-board seam between ranks 4 and 5 (at coord 4)."""
    best = None
    for axis in (0, 1):
        use = np.abs(uv[:, axis] - 4) > 0.5                 # corners on the seam line itself are unreliable
        for g in list(np.arange(-0.05, 0.40, 0.01)) + [0.0]:
            t = uv[use].copy()
            t[t[:, axis] > 4, axis] += g
            H, _ = cv2.findHomography(t.astype(np.float32), px[use].astype(np.float32), 0)
            if H is None:
                continue
            e = np.linalg.norm(cv2.perspectiveTransform(t.astype(np.float32).reshape(-1, 1, 2), H).reshape(-1, 2) - px[use], axis=1)
            score = float(np.sqrt(np.mean(e ** 2)))
            if best is None or score < best[0]:
                best = (score, axis, g)
    _, axis, g0 = best
    for g in np.arange(g0 - 0.01, g0 + 0.0101, 0.002):       # refine
        use = np.abs(uv[:, axis] - 4) > 0.5
        t = uv[use].copy(); t[t[:, axis] > 4, axis] += g
        H, _ = cv2.findHomography(t.astype(np.float32), px[use].astype(np.float32), 0)
        e = np.linalg.norm(cv2.perspectiveTransform(t.astype(np.float32).reshape(-1, 1, 2), H).reshape(-1, 2) - px[use], axis=1)
        score = float(np.sqrt(np.mean(e ** 2)))
        if score < best[0] - 1e-9:
            best = (score, axis, g)
    _, axis, g = best
    use = np.abs(uv[:, axis] - 4) > 0.5
    t = uv[use].copy(); t[t[:, axis] > 4, axis] += g
    H, _ = cv2.findHomography(t.astype(np.float32), px[use].astype(np.float32), 0)
    e = np.linalg.norm(cv2.perspectiveTransform(t.astype(np.float32).reshape(-1, 1, 2), H).reshape(-1, 2) - px[use], axis=1)
    keep = e < max(3.0, 2.5 * np.median(e))                  # drop stray corners, refit once
    H, _ = cv2.findHomography(t[keep].astype(np.float32), px[use][keep].astype(np.float32), 0)
    e = np.linalg.norm(cv2.perspectiveTransform(t[keep].astype(np.float32).reshape(-1, 1, 2), H).reshape(-1, 2) - px[use][keep], axis=1)
    return axis, float(g), H, float(np.sqrt(np.mean(e ** 2)))


def _white_side(image_bgr: np.ndarray, H_corner: np.ndarray) -> str:
    """Which edge of the picture the White pieces are on: they are cream (yellowish); squares are neutral."""
    lab = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB)
    cream = ((lab[..., 2] > 136) & (lab[..., 0] > 150)).astype(np.uint8)       # b* well above neutral, bright
    strips = {"top": (0, 8, 0, 2), "bottom": (0, 8, 6, 8), "left": (0, 2, 0, 8), "right": (6, 8, 0, 8)}
    score = {}
    for name, (x0, x1, y0, y1) in strips.items():
        quad = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]).reshape(-1, 1, 2)
        px = cv2.perspectiveTransform(quad, H_corner).reshape(-1, 2).astype(np.int32)
        m = np.zeros(cream.shape, np.uint8)
        cv2.fillConvexPoly(m, px, 1)
        score[name] = int((cream * m).sum())
    ranked = sorted(score, key=score.get, reverse=True)
    if score[ranked[0]] < 3 * max(1, score[ranked[1]]) and score[ranked[0]] < 1500:
        raise BoardNotFound("can't tell which side holds the white pieces")
    return ranked[0]


def _orient(white_side: str) -> np.ndarray:
    """Affine map (file, rank, 1) -> lattice coords, given the side of the picture the White pieces are on.

    Lattice coords (u right, v down in the board's own frame) run 0..8 and the board centre is (4, 4).
    Seen from White's side, files grow to the viewer's right and ranks grow away from the viewer.
    """
    d = {"bottom": (0, 1), "top": (0, -1), "left": (-1, 0), "right": (1, 0)}[white_side]      # towards White
    fx, fy = -d[0], -d[1]                                                       # viewer's facing direction
    right = (-fy, fx)                                                           # viewer's right-hand direction
    M = np.eye(3)
    M[:2, 0] = right                                                            # file axis
    M[:2, 1] = (fx, fy)                                                         # rank axis
    M[:2, 2] = [4 - 3.5 * right[0] - 3.5 * fx, 4 - 3.5 * right[1] - 3.5 * fy]   # a1 centre
    return M
