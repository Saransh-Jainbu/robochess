import random
import sys
from pathlib import Path

import chess
import numpy as np
import pytest

PKG = Path(__file__).resolve().parents[1] / "ros2_ws" / "src" / "robochess"
sys.path.insert(0, str(PKG))

from robochess.core.move_detection import (DetectionStatus, affected_squares,  # noqa: E402
                                           expected_changes, match_move_from_changes)
from robochess.vision.board_vision import BoardWarp, MotionGate, change_scores  # noqa: E402
from robochess.vision.sim_camera import SimWorld, square_xy  # noqa: E402


def scores_for(squares, value=0.8, noise=0.02, seed=0):
    rng = np.random.default_rng(seed)
    s = rng.uniform(0, noise, 64).astype(np.float32)
    for sq in squares:
        s[chess.parse_square(sq) if isinstance(sq, str) else sq] = value
    return s


# ---------------- matching from change scores (fast, no rendering) ----------------
def test_simple_and_capture_moves():
    b = chess.Board()
    assert match_move_from_changes(b, scores_for(["e2", "e4"])).move.uci() == "e2e4"
    b = chess.Board("rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2")
    assert match_move_from_changes(b, scores_for(["e4", "d5"])).move.uci() == "e4d5"


def test_castling_beats_plain_king_move():
    b = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    res = match_move_from_changes(b, scores_for(["e1", "f1", "g1", "h1"]))
    assert res.status is DetectionStatus.OK and res.move.uci() == "e1g1"
    assert affected_squares(b, chess.Move.from_uci("e1c1")) == {chess.E1, chess.C1, chess.A1, chess.D1}


def test_no_change_occlusion_and_nonsense():
    b = chess.Board()
    assert match_move_from_changes(b, scores_for([])).status is DetectionStatus.NO_CHANGE
    hand = ["c3", "d3", "e3", "c4", "d4", "e4", "d5"]
    assert match_move_from_changes(b, scores_for(hand)).status is DetectionStatus.OCCLUDED
    assert match_move_from_changes(b, scores_for(["e2", "e5"])).status is DetectionStatus.INVALID


def test_expected_changes_after_robot_move():
    a = chess.Board()
    a.push_uci("e2e4")
    b = a.copy()
    b.push_uci("e7e5")
    assert expected_changes(a.fen(), b.fen()) == {chess.E7, chess.E5}


# ---------------- full pixel pipeline on the simulated camera ----------------
@pytest.fixture(scope="module")
def sim():
    w = SimWorld(seed=3)
    return w, BoardWarp(w.corners)


def frames(w, warp, before, move):
    w.pieces = w._pieces_of(before)
    a = warp.warp(w.render())
    after = before.copy()
    after.push(move)
    w.pieces = w._pieces_of(after)
    return a, warp.warp(w.render())


def test_pixels_to_moves_random_games(sim):
    w, warp = sim
    rng = random.Random(11)
    b = chess.Board()
    for _ in range(24):
        if b.is_game_over():
            break
        mv = rng.choice(list(b.legal_moves))
        a, c = frames(w, warp, b, mv)
        res = match_move_from_changes(b, change_scores(a, c))
        assert res.status is DetectionStatus.OK and res.move == mv, (b.fen(), mv.uci(), str(res))
        b.push(mv)


@pytest.mark.parametrize("fen,uci", [
    ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "e5d6"),          # en passant
    ("1r2k3/P7/8/8/8/8/8/4K3 w - - 0 1", "a7b8q"),          # capture + promotion
    ("r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 1", "e1c1"),
])
def test_pixels_special_moves(sim, fen, uci):
    w, warp = sim
    b = chess.Board(fen)
    a, c = frames(w, warp, b, chess.Move.from_uci(uci))
    assert match_move_from_changes(b, change_scores(a, c)).move.uci() == uci


def test_hand_over_board_is_never_a_move(sim):
    w, warp = sim
    b = chess.Board()
    w.pieces = w._pieces_of(b)
    ref = warp.warp(w.render())
    x, y = square_xy(chess.D4)
    w.actor = {"kind": "hand", "x": x, "y": y, "carry": None}
    cur = warp.warp(w.render())
    w.actor = None
    assert match_move_from_changes(b, change_scores(ref, cur)).status is not DetectionStatus.OK


def test_motion_gate_waits_for_stillness(sim):
    w, warp = sim
    gate = MotionGate(settle_s=1.0)
    still = warp.warp(w.render(noise=0))
    x, y = square_xy(chess.E4)
    w.actor = {"kind": "hand", "x": x, "y": y, "carry": None}
    hand = warp.warp(w.render(noise=0))
    w.actor = None
    t = 0.0
    assert not gate.update(still, t)
    assert not gate.update(hand, t + 0.1)            # motion resets the timer
    assert not gate.update(still, t + 0.2)           # hand leaving is motion too
    assert not gate.update(still, t + 0.3)           # first still frame: timer starts
    assert not gate.update(still, t + 1.0)
    assert gate.update(still, t + 1.4)               # still for > 1 s
