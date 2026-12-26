import shutil
import sys
from pathlib import Path

import chess
import pytest

PKG = Path(__file__).resolve().parents[1] / "ros2_ws" / "src" / "robochess"
sys.path.insert(0, str(PKG))

from robochess.core.arm import DryRunArm  # noqa: E402
from robochess.core.board_geometry import BoardGeometry  # noqa: E402
from robochess.core.game import ChessGame, describe_move  # noqa: E402
from robochess.core.move_detection import (DetectionStatus, board_to_colormap,  # noqa: E402
                                           board_to_occupancy, detect_move)
from robochess.core.move_planner import GRAVEYARD, plan_move  # noqa: E402
from robochess.core.voice_parser import parse_spoken_move  # noqa: E402


def after(board, uci, colour=True):
    b = board.copy()
    b.push_uci(uci)
    return board_to_colormap(b) if colour else board_to_occupancy(b)


# ---------------- move detection ----------------
def test_detect_simple_move_occupancy_only():
    b = chess.Board()
    r = detect_move(b, after(b, "e2e4", colour=False))
    assert r.status is DetectionStatus.OK and r.move.uci() == "e2e4"


def test_detect_no_change():
    b = chess.Board()
    assert detect_move(b, board_to_colormap(b)).status is DetectionStatus.NO_CHANGE


def test_detect_capture_needs_colour():
    # White queen on d1 can capture on d7 or a4... make two captures from same piece
    b = chess.Board("4k3/8/8/1p3p2/8/3Q4/8/4K3 w - - 0 1")
    occ = after(b, "d3b5", colour=False)
    assert detect_move(b, occ).status is DetectionStatus.AMBIGUOUS
    col = after(b, "d3b5", colour=True)
    r = detect_move(b, col)
    assert r.status is DetectionStatus.OK and r.move.uci() == "d3b5"


def test_detect_castling_and_en_passant():
    b = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    assert detect_move(b, after(b, "e1g1")).move.uci() == "e1g1"
    b = chess.Board("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1")
    assert detect_move(b, after(b, "e5d6")).move.uci() == "e5d6"


def test_detect_illegal_change():
    b = chess.Board()
    obs = board_to_colormap(b)
    obs[chess.E2], obs[chess.E5] = None, "w"   # pawn jumped 3 squares
    assert detect_move(b, obs).status is DetectionStatus.INVALID


def test_detect_promotion_defaults_to_queen():
    b = chess.Board("4k3/P7/8/8/8/8/8/4K3 w - - 0 1")
    r = detect_move(b, after(b, "a7a8q"))
    assert r.status is DetectionStatus.OK and r.move.promotion == chess.QUEEN


# ---------------- voice parser ----------------
@pytest.mark.parametrize("text,uci", [
    ("pawn to e4", "e2e4"),
    ("e4", "e2e4"),
    ("knight to f3", "g1f3"),
    ("night to f three", "g1f3"),
    ("e two to e four", "e2e4"),
    ("g1 to f3", "g1f3"),
])
def test_voice_opening(text, uci):
    r = parse_spoken_move(text, chess.Board())
    assert r.ok, r.message
    assert r.move.uci() == uci


def test_voice_castle_and_promotion():
    b = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    assert parse_spoken_move("castle kingside", b).move.uci() == "e1g1"
    assert parse_spoken_move("castle queen side", b).move.uci() == "e1c1"
    assert not parse_spoken_move("castle", b).ok            # ambiguous
    b = chess.Board("4k3/P7/8/8/8/8/8/4K3 w - - 0 1")
    assert parse_spoken_move("a7 to a8 queen", b).move.uci() == "a7a8q"
    assert parse_spoken_move("pawn to a8 knight", b).move.uci() == "a7a8n"


def test_voice_ambiguous_and_illegal():
    b = chess.Board("4k3/8/8/8/8/8/8/R3K2R w - - 0 1")
    r = parse_spoken_move("rook to d1", b)
    assert r.ok  # only a1 rook can reach d1 (h1 blocked by king)
    b = chess.Board("4k3/8/8/8/8/8/8/R6R w - - 0 1")
    r = parse_spoken_move("rook to d1", b)
    assert not r.ok and len(r.candidates) == 2
    assert not parse_spoken_move("queen to e4", chess.Board()).ok


# ---------------- move planner ----------------
def test_plan_capture_castle_ep():
    b = chess.Board("4k3/8/8/1p6/8/3Q4/8/4K3 w - - 0 1")
    acts = plan_move(b, chess.Move.from_uci("d3b5"))
    assert [(a.pick, a.place) for a in acts] == [("b5", GRAVEYARD), ("d3", "b5")]

    b = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 1")
    acts = plan_move(b, chess.Move.from_uci("e8c8"))
    assert [(a.pick, a.place) for a in acts] == [("e8", "c8"), ("a8", "d8")]

    b = chess.Board("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1")
    acts = plan_move(b, chess.Move.from_uci("e5d6"))
    assert acts[0].pick == "d5" and acts[0].place == GRAVEYARD


def test_describe_move():
    b = chess.Board()
    assert describe_move(b, chess.Move.from_uci("g1f3")) == "I play knight from g1 to f3."


# ---------------- geometry + dry-run arm ----------------
def test_geometry_and_dry_run():
    geo = BoardGeometry(a1=(400, -175, 10), h1=(400, 175, 10), a8=(750, -175, 10),
                        graveyard=(575, -320, 10), reserve=(575, 320, 10))
    assert geo.square_size == pytest.approx(50.0)
    assert geo.square_center("h8") == pytest.approx((750, 175, 10))
    assert geo.square_center("e4") == pytest.approx((550, 25, 10))
    arm = DryRunArm(geo, verbose=False)
    arm.execute(plan_move(chess.Board(), chess.Move.from_uci("e2e4")))
    assert arm.log[-1] == "HOME" and sum("CLOSE" in s for s in arm.log) == 1


def test_board_yaml_loads():
    geo = BoardGeometry.from_yaml(PKG / "config" / "board.yaml")
    assert geo.square_size > 0


# ---------------- engine (needs stockfish installed) ----------------
@pytest.mark.skipif(not (shutil.which("stockfish") or shutil.which("stockfish", path="/usr/games")),
                    reason="stockfish not installed")
def test_engine_plays_legal_move():
    with ChessGame(chess.BLACK) as g:
        g.push_human(chess.Move.from_uci("e2e4"))
        mv = g.best_robot_move()
        assert g.is_legal(mv)
