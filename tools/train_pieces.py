"""Train / test the piece-type model on the photos made by tools/collect_pieces.py (captures/train/).

    python3 tools/train_pieces.py --cv       # leave-one-square-out: train without one moved piece's crop at a square, test on it
    python3 tools/train_pieces.py            # train on everything and save config/piece_model_{w,b}.xml
"""
import json
import sys
from pathlib import Path

import chess
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ros2_ws/src/robochess"))
from robochess.vision.board_finder import find_board                                     # noqa: E402
from robochess.vision.piece_classifier import PieceModel, TYPES, features, square_crop   # noqa: E402

TRAIN = ROOT / "captures/train"
STATIC_EVERY = 6          # pieces standing still look the same in every photo: use them in 1 of N photos


def collect():
    """[(img, fit, square, colour, type, group, moved)]  group = 'piece@square' of the moved piece"""
    rows = []
    for i, line in enumerate(open(TRAIN / "labels.jsonl")):
        d = json.loads(line)
        img = cv2.imread(str(TRAIN / d["file"]))
        try:
            fit = find_board(img)
        except Exception:
            continue
        b = chess.Board(d["fen"] + " w - - 0 1")
        moved = chess.parse_square(d["note"].split("@")[1]) if "@" in d["note"] else None
        for sq, p in b.piece_map().items():
            if chess.square_name(sq) in d.get("exclude", []):
                continue
            is_moved = sq == moved
            if not is_moved and i % STATIC_EVERY:
                continue
            rows.append((img, fit, sq, p.color, p.symbol().lower(), f"{i}:{d['note']}" if is_moved else None, is_moved))
    return rows


def build(rows, color, augment=True):
    X, y, g = [], [], []
    for img, fit, sq, c, t, group, moved in rows:
        if c != color:
            continue
        variants = [(0, 0, 0.0, 1.0)]
        if augment:
            variants += [(dx, dy, rot, gain) for dx, dy, rot, gain in ((3, 0, 0, 1.0), (-3, 0, 6, 0.85), (0, 3, -6, 1.15), (0, -3, 0, 0.9))]
        for dx, dy, rot, gain in variants:
            X.append(features(square_crop(img, fit, sq, dx, dy, rot, gain)))
            y.append(TYPES.index(t))
            g.append(group or "")
    return np.array(X, np.float32), np.array(y), np.array(g)


def main():
    rows = collect()
    print(f"{len(rows)} labelled crops, {sum(r[-1] for r in rows)} of moved pieces")
    if "--cv" in sys.argv:
        for color in (True, False):
            X, y, g = build(rows, color)
            groups = sorted(set(g) - {""})
            ok = tot = 0
            miss = []
            folds = [groups[k::5] for k in range(5)]               # 5 folds of moved-piece crops
            for held in folds:
                te = np.isin(g, held)
                s = PieceModel.train_one(X[~te], y[~te])
                pred = s.predict(X[te])[1].reshape(-1).astype(int)
                for gg, yy, pp in zip(g[te], y[te], pred):
                    tot += 1; ok += int(yy == pp)
                    if yy != pp:
                        miss.append((gg.split(":")[1], TYPES[pp]))
            print("white" if color else "black", f"new-square accuracy {ok}/{tot} = {ok / max(tot, 1):.1%}", "confused:", miss[:20])
        return
    model = PieceModel({})
    for color in (True, False):
        X, y, _ = build(rows, color)
        model.svm[color] = PieceModel.train_one(X, y)
        print("trained", "white" if color else "black", X.shape)
    model.save()


main()
