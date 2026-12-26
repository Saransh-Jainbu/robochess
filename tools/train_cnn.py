"""Train the piece-type network (ResNet-18, GPU) on captures/train/ and test it on squares it has not seen.

    python3 tools/train_cnn.py --cv        # 5 folds: hold out moved-piece crops, report accuracy per piece type
    python3 tools/train_cnn.py             # train on everything, save config/piece_cnn.pt
"""
import json
import random
import sys
import time
from pathlib import Path

import chess
import cv2
import numpy as np
import torch
import torch.nn as nn
import torchvision

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ros2_ws/src/robochess"))
from robochess.vision.board_finder import find_board                      # noqa: E402
from robochess.vision.piece_classifier import TYPES, square_crop          # noqa: E402

TRAIN = ROOT / "captures/train"
OUT = ROOT / "ros2_ws/src/robochess/config/piece_cnn.pt"
SZ, CROP = 96, 0.70
dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")


def collect():
    rows = []                                           # (image index, fit, square, type, moved-group or None)
    imgs, fits = [], []
    for i, line in enumerate(open(TRAIN / "labels.jsonl")):
        d = json.loads(line)
        img = cv2.imread(str(TRAIN / d["file"]))
        try:
            fit = find_board(img)
        except Exception:
            continue
        imgs.append(img); fits.append(fit)
        b = chess.Board(d["fen"] + " w - - 0 1")
        moved = chess.parse_square(d["note"].split("@")[1]) if "@" in d["note"] else None
        for sq, p in b.piece_map().items():
            if chess.square_name(sq) in d.get("exclude", []):
                continue
            rows.append((len(imgs) - 1, sq, TYPES.index(p.symbol().lower()), f"{i}" if sq == moved else None))
    return imgs, fits, rows


class Data(torch.utils.data.Dataset):
    def __init__(self, imgs, fits, rows, train):
        self.imgs, self.fits, self.rows, self.train = imgs, fits, rows, train

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, k):
        i, sq, y, _ = self.rows[k]
        if self.train:
            a = dict(dx=random.randint(-8, 8), dy=random.randint(-8, 8), rot=random.uniform(-12, 12), gain=random.uniform(0.75, 1.25))
        else:
            a = {}
        g = square_crop(self.imgs[i], self.fits[i], sq, size=SZ, crop=CROP, **a)
        x = torch.from_numpy(g).float().div(255).sub(0.45).div(0.25)[None].repeat(3, 1, 1)
        if self.train:
            x = x + 0.05 * torch.randn_like(x)
        return x, y


def make_model():
    try:
        m = torchvision.models.resnet18(weights=torchvision.models.ResNet18_Weights.DEFAULT)
    except Exception as e:
        print("(no pretrained weights:", e, ")")
        m = torchvision.models.resnet18(weights=None)
    m.fc = nn.Linear(m.fc.in_features, len(TYPES))
    return m.to(dev)


def train(imgs, fits, rows, epochs=14):
    ds = Data(imgs, fits, rows, True)
    cnt = np.bincount([r[2] for r in rows], minlength=6).astype(float)
    w = torch.tensor([1.0 / max(c, 1) for c in cnt])[[r[2] for r in rows]]            # every piece type equally often
    sampler = torch.utils.data.WeightedRandomSampler(w, num_samples=2400, replacement=True)
    dl = torch.utils.data.DataLoader(ds, batch_size=64, sampler=sampler, num_workers=4)
    m = make_model()
    opt = torch.optim.AdamW(m.parameters(), 1e-3, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 2e-3, total_steps=epochs * len(dl))
    for ep in range(epochs):
        m.train()
        for x, y in dl:
            loss = nn.functional.cross_entropy(m(x.to(dev)), y.to(dev), label_smoothing=0.05)
            opt.zero_grad(); loss.backward(); opt.step(); sched.step()
    return m


def evaluate(m, imgs, fits, rows):
    m.eval()
    dl = torch.utils.data.DataLoader(Data(imgs, fits, rows, False), batch_size=128, num_workers=4)
    pred = []
    with torch.no_grad():
        for x, _ in dl:
            pred += m(x.to(dev)).argmax(1).cpu().tolist()
    return pred


def main():
    t0 = time.time()
    imgs, fits, rows = collect()
    print(f"{len(rows)} crops from {len(imgs)} photos; device {dev}", flush=True)
    if "--cv" in sys.argv:
        moved = sorted({r[3] for r in rows if r[3]}, key=int)
        folds = [set(moved[k::5]) for k in range(5)]
        ok = tot = 0
        per = {t: [0, 0] for t in TYPES}
        wrong = []
        for held in folds:
            tr = [r for r in rows if r[3] not in held]
            te = [r for r in rows if r[3] in held]
            m = train(imgs, fits, tr)
            for r, p in zip(te, evaluate(m, imgs, fits, te)):
                tot += 1; ok += int(p == r[2]); per[TYPES[r[2]]][0] += int(p == r[2]); per[TYPES[r[2]]][1] += 1
                if p != r[2]:
                    wrong.append((TYPES[r[2]], chess.square_name(r[1]), TYPES[p]))
            print(f"  fold done, running accuracy {ok}/{tot}  ({time.time() - t0:.0f}s)", flush=True)
        print(f"new-square accuracy {ok}/{tot} = {ok / tot:.1%}")
        print("per type:", {t: f"{a}/{b}" for t, (a, b) in per.items()})
        print("wrong (true, square, seen):", wrong[:30])
        return
    m = train(imgs, fits, rows, epochs=20)
    torch.save(m.state_dict(), OUT)
    print("saved", OUT)


main()
