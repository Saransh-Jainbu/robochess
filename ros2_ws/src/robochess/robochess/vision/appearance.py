"""Tell pieces apart by how they look, so two pieces swapped on their squares are noticed.

The colour map alone can't see a knight and a bishop trade places (both white, both still there).
Right after a position is established, every occupied square's picture is remembered; later, a square
whose picture no longer matches (beyond camera noise and a nudged piece) holds a different piece."""
from __future__ import annotations

import chess
import cv2
import numpy as np

SZ = 48
MARGIN = 8                 # px of slack around the window, used to forgive a piece that sits slightly off-centre
CHANGED_ABOVE = 11.0       # mean grey-level difference; camera noise on an untouched piece stays below ~9 (mostly ~2)


def crops(image_bgr: np.ndarray, fit, squares) -> dict[str, np.ndarray]:
    c, h = fit.centres_px(), int(fit.square_px * 0.62)
    g = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    out = {}
    for sq in squares:
        f, r = chess.square_file(sq), chess.square_rank(sq)
        cx, cy = (int(v) for v in c[f][r])
        out[chess.square_name(sq)] = g[cy - h - MARGIN:cy + h + MARGIN, cx - h - MARGIN:cx + h + MARGIN].copy()
    return out


def distance(now: np.ndarray, ref: np.ndarray) -> float:
    h = (min(ref.shape) - 2 * MARGIN) // 2
    r = cv2.GaussianBlur(cv2.resize(ref[MARGIN:MARGIN + 2 * h, MARGIN:MARGIN + 2 * h], (SZ, SZ)).astype(np.float32), (5, 5), 0)
    best = 1e9
    for dy in range(-MARGIN, MARGIN + 1, 4):
        for dx in range(-MARGIN, MARGIN + 1, 4):
            w = now[MARGIN + dy:MARGIN + dy + 2 * h, MARGIN + dx:MARGIN + dx + 2 * h]
            w = cv2.GaussianBlur(cv2.resize(w, (SZ, SZ)).astype(np.float32), (5, 5), 0)
            best = min(best, float(np.abs(w - r).mean()))
    return best


def changed_squares(refs: dict[str, np.ndarray], now: dict[str, np.ndarray], above: float = CHANGED_ABOVE) -> list[str]:
    return sorted(n for n in refs if n in now and distance(now[n], refs[n]) > above)


DRIFT_BELOW = 0.8 * CHANGED_ABOVE   # a square this close to its picture is "the same piece": follow slow light changes
DRIFT_RATE = 0.15                   # how much of each new look is blended into the remembered picture


def follow_light(refs: dict[str, np.ndarray], now: dict[str, np.ndarray], dist: dict[str, float]) -> None:
    """Slow lighting changes (daylight fading, a lamp, a shadow creeping) must not look like a swap: pull the
    remembered picture of every unchanged square a little towards how it looks now. A swap is sudden, so the
    square jumps above the limit at once and is never blended."""
    for n, d in dist.items():
        if d < DRIFT_BELOW and n in refs and n in now and refs[n].shape == now[n].shape:
            refs[n] = cv2.addWeighted(refs[n], 1 - DRIFT_RATE, now[n], DRIFT_RATE, 0)
