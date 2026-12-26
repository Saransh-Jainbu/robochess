"""Training mode for the piece-type model: the arm moves every piece to a few squares and photographs it there.

Run with the game server STOPPED, the board in the standard start position, the E-stop in hand
(needs the ROS environment, like the other arm scripts; start it from ros2_ws/src/robochess):

    python3 /path/to/tools/collect_pieces.py --look      # one photo of the board, no moving
    python3 /path/to/tools/collect_pieces.py [--speed 70] [--hops 3]

Each piece goes: home -> hop squares on ranks 4-5 (nothing beside them) -> home, with a photo after every
placement. The photos and the position they show (so every piece's type per square) go to captures/train/.
"""
import argparse
import json
import random
import sys
from pathlib import Path

import chess
import cv2

from robochess.core.board_geometry import BoardGeometry
from robochess.core.grasp_planner import GraspBlocked, best_wrist
from robochess.real_arm import ArmError, RealArm

OUT = Path(__file__).resolve().parents[1] / "captures" / "train"
ap = argparse.ArgumentParser()
ap.add_argument("--look", action="store_true")
ap.add_argument("--speed", type=float, default=70.0)
ap.add_argument("--hops", type=int, default=3)
ap.add_argument("--skip", default="", help="squares to leave alone and not label, e.g. a8,b8")
ap.add_argument("--only", default="", help="comma list of home squares to do, e.g. b1,g1")
a = ap.parse_args()

OUT.mkdir(parents=True, exist_ok=True)
geo = BoardGeometry.from_yaml("config/board.yaml")
arm = RealArm(geo, speed_pct=a.speed)
board = chess.Board()
arm.set_board(board)
log = OUT / "labels.jsonl"
n = [sum(1 for _ in open(log))] if log.exists() else [0]


def shoot(note):
    arm.scan(board)
    img = arm.last_look[0]
    n[0] += 1
    name = f"train_{n[0]:04d}.jpg"
    cv2.imwrite(str(OUT / name), img)
    with open(log, "a") as f:
        f.write(json.dumps({"file": name, "fen": board.board_fen(), "note": note, "exclude": skip_names}) + "\n")
    print("   photo", name, note, flush=True)


if a.look:
    arm.home()
    arm.scan(board)
    cv2.imwrite("/tmp/claude-1000/s/966863730037/scratchpad/look.jpg", arm.last_look[0])
    print("saved look.jpg")
    sys.exit()

skip_names = [x for x in a.skip.split(",") if x]
rng = random.Random(7)
pool = [chess.square(f, r) for f in range(8) for r in (3, 4)]          # ranks 4 and 5: no neighbours at all
order = []
for color in (chess.WHITE, chess.BLACK):
    r1, r2 = (0, 1) if color else (7, 6)
    row = lambda files, rk: [chess.square(f, rk) for f in files]
    order += row((1, 6), r1) + row((1, 3, 4, 6), r2) + row((2, 5, 0, 7, 3, 4), r1)     # knights, some pawns, bishops, rooks, queen, king
order = [s for s in order if chess.square_name(s) not in skip_names]
if a.only:
    keep = {chess.parse_square(s) for s in a.only.split(",")}
    order = [s for s in order if s in keep]

arm.home()
shoot("start")
for i, home in enumerate(order, 1):
    p = board.piece_at(home)
    name, sym = chess.square_name(home), p.symbol()
    targets = rng.sample(pool, a.hops)
    print(f"[{i}/{len(order)}] {sym} {name} -> " + " ".join(chess.square_name(t) for t in targets) + f" -> {name}", flush=True)
    try:
        best_wrist(board, home, sym)                                # can the gripper reach it at all?
    except GraspBlocked as e:
        print("   skipped:", e, flush=True)
        continue
    here = home
    for dest in targets + [home]:
        try:
            arm.pick(chess.square_name(here), sym)
            board.remove_piece_at(here)
            arm.place(chess.square_name(dest), sym)
            board.set_piece_at(dest, p)
        except ArmError as e:
            print("   STOP: piece not where expected:", e, flush=True)
            raise
        here = dest
        shoot(f"{sym}@{chess.square_name(dest)}")
arm.home()
print("done; board should be the start position again", flush=True)
