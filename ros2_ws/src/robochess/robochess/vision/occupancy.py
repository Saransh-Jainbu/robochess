"""Which squares hold a white piece, a black piece, or nothing, from the wrist-camera photo.

Classic OpenCV, no neural net: white pieces are cream (high LAB b*), black pieces add edges to
an otherwise flat square. Piece *type* is not recognised here; the game state knows it.

    python3 -m robochess.vision.occupancy [IMAGE]      # prints the board, rank 8 at the top
"""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

from .board_finder import find_board

REPO = Path(__file__).resolve().parents[5]


def read_board(image_bgr: np.ndarray, expected: dict[str, str] | None = None, return_fit: bool = False):
    """{'e4': 'W' | 'B'} for every occupied square (empty squares are left out).

    `expected` (the position the game thinks is on the board) is a prior: a square expected to hold a
    piece of that colour needs only weak evidence to keep it, one expected empty needs strong evidence
    to get a piece. So a dark piece on a dark square (weak contrast) isn't lost, and shadows or a
    hand's edge don't invent pieces."""
    fit = find_board(image_bgr)
    centres, s = fit.centres_px(), fit.square_px
    lab = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB)
    edge = cv2.Canny(cv2.GaussianBlur(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0), 40, 110)
    h, out = int(s * 0.30), {}
    for f in range(8):
        for r in range(8):
            name = "abcdefgh"[f] + str(r + 1)
            cx, cy = (int(v) for v in centres[f][r])
            sl = (slice(cy - h, cy + h), slice(cx - h, cx + h))
            cream = float(lab[sl][..., 2].astype(float).mean())      # LAB b*: white pieces are cream
            dark = float((edge[sl] > 0).mean())                      # edges: black pieces on any square
            prior = expected.get(name) if expected else None
            white_t = {"W": 131.0, None: 135.0, "B": 136.5}[prior] if expected else 135.0
            black_t = {"B": 0.0002, None: 0.003, "W": 0.004}[prior] if expected else 0.003
            if cream > white_t:
                out[name] = "W"
            elif dark > black_t:
                out[name] = "B"
    return (out, fit) if return_fit else out


def render(occ: dict[str, str]) -> str:
    rows = ["    a b c d e f g h"]
    for r in range(8, 0, -1):
        rows.append(f"{r}   " + " ".join(occ.get("abcdefgh"[f] + str(r), ".") for f in range(8)))
    return "\n".join(rows)


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "captures" / "latest.jpg"
    print(render(read_board(cv2.imread(str(path)))))
