"""Which piece is on a square? A small machine-learning model (HOG features + SVM, OpenCV only).

Colour comes from the occupancy reader; this model only decides the TYPE (pawn / knight / bishop /
rook / queen / king) from a picture of the square. One model per colour. Train it with
`python3 tools/train_pieces.py` from the photos the server has kept; use it to check a position:

    wrong = check_position(image, fit, board)    # -> {'a8': ('n', 'r')}  (what's there, what the game expects)
"""
from __future__ import annotations

from pathlib import Path

import chess
import cv2
import numpy as np

CONFIG = Path(__file__).resolve().parents[2] / "config"
TYPES = "pnbrqk"
SIZE = 64
import os
CROP = float(os.environ.get('PIECE_CROP', '0.80'))
HOG = cv2.HOGDescriptor((SIZE, SIZE), (32, 32), (16, 16), (16, 16), 9)


def square_crop(image_bgr: np.ndarray, fit, sq: int, dx: int = 0, dy: int = 0, rot: float = 0.0, gain: float = 1.0,
                size: int = SIZE, crop: float | None = None) -> np.ndarray:
    """A grey picture around the square's centre, wide enough for the piece's whole head (tall pieces lean)."""
    f, r = chess.square_file(sq), chess.square_rank(sq)
    cx, cy = (int(v) for v in fit.centres_px()[f][r])
    h = int(fit.square_px * (crop or CROP))
    g = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    pad = h + 12
    g = cv2.copyMakeBorder(g, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    cx, cy = cx + pad + dx, cy + pad + dy
    big = g[cy - h - 8:cy + h + 8, cx - h - 8:cx + h + 8]
    if rot:
        M = cv2.getRotationMatrix2D((big.shape[1] / 2, big.shape[0] / 2), rot, 1.0)
        big = cv2.warpAffine(big, M, (big.shape[1], big.shape[0]), borderMode=cv2.BORDER_REPLICATE)
    out = cv2.resize(big[8:-8, 8:-8], (size, size), interpolation=cv2.INTER_AREA).astype(np.float32) * gain
    out = np.clip(out, 0, 255).astype(np.uint8)
    return cv2.createCLAHE(2.0, (4, 4)).apply(out)           # same look under brighter / dimmer light


def features(crop: np.ndarray) -> np.ndarray:
    return HOG.compute(crop).reshape(-1).astype(np.float32)


class PieceModel:
    def __init__(self, svm: dict | None = None):
        self.svm = svm or {}

    @staticmethod
    def path(color: bool) -> Path:
        return CONFIG / f"piece_model_{'w' if color else 'b'}.xml"

    @classmethod
    def load(cls) -> "PieceModel | None":
        svm = {}
        for color in (True, False):
            p = cls.path(color)
            if not p.exists():
                return None
            svm[color] = cv2.ml.SVM_load(str(p))
        return cls(svm)

    @staticmethod
    def train_one(X: np.ndarray, y: np.ndarray):
        s = cv2.ml.SVM_create()
        s.setType(cv2.ml.SVM_C_SVC)
        s.setKernel(cv2.ml.SVM_RBF)
        s.setC(10.0)
        s.setGamma(0.5 / X.shape[1] * 4)
        if os.environ.get('PIECE_BAL'):                      # rare piece types count as much as the many pawns
            cnt = np.bincount(y.astype(int), minlength=6).astype(np.float32)
            w = np.where(cnt > 0, cnt.sum() / (6 * np.maximum(cnt, 1)), 1.0).astype(np.float32)
            s.setClassWeights(w.reshape(-1, 1))
        s.train(X, cv2.ml.ROW_SAMPLE, y.astype(np.int32))
        return s

    def save(self) -> None:
        for color, s in self.svm.items():
            s.save(str(self.path(color)))

    def predict(self, image_bgr: np.ndarray, fit, sq: int, color: bool) -> str:
        x = features(square_crop(image_bgr, fit, sq))[None]
        return TYPES[int(self.svm[color].predict(x)[1][0, 0])]


def check_position(model: PieceModel, image_bgr: np.ndarray, fit, board: chess.Board) -> dict[str, tuple[str, str]]:
    """Squares where the model sees another piece type than the game expects: {'a8': (seen, expected)}."""
    bad = {}
    for sq, p in board.piece_map().items():
        seen = model.predict(image_bgr, fit, sq, p.color)
        if seen != p.symbol().lower():
            bad[chess.square_name(sq)] = (seen, p.symbol().lower())
    return bad
