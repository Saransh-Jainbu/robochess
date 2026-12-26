"""Terminal game: play RoboChess end-to-end without camera or arm.

  python3 -m robochess.cli                 # type moves: 'e2e4', 'Nf3', 'knight to f3'
  python3 -m robochess.cli --skill 3       # weaker engine
  python3 -m robochess.cli --board config/board.yaml   # dry-run arm prints XYZ targets

Human = White, robot = Black (as in the proposal).
"""
from __future__ import annotations

import argparse
from pathlib import Path

import chess

from .core.game import ChessGame, EngineConfig, describe_move
from .core.move_planner import plan_move
from .core.voice_parser import parse_spoken_move

DEFAULT_BOARD = Path(__file__).resolve().parent.parent / "config" / "board.yaml"


def read_human_move(board: chess.Board, text: str) -> chess.Move | None:
    text = text.strip()
    for parse, arg in ((chess.Move.from_uci, text.lower()), (board.parse_san, text)):
        try:
            mv = parse(arg)
            if mv in board.legal_moves:
                return mv
        except ValueError:
            pass
    res = parse_spoken_move(text, board)
    if res.ok:
        return res.move
    print("  ✗", res.message)
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", type=int, default=10)
    ap.add_argument("--time", type=float, default=0.5)
    ap.add_argument("--stockfish", default=None)
    ap.add_argument("--board", default=str(DEFAULT_BOARD),
                    help="board calibration yaml; enables dry-run arm output")
    ap.add_argument("--no-arm", action="store_true")
    args = ap.parse_args()

    arm = None
    if not args.no_arm and Path(args.board).exists():
        from .core.arm import DryRunArm
        from .core.board_geometry import BoardGeometry
        arm = DryRunArm(BoardGeometry.from_yaml(args.board))

    cfg = EngineConfig(path=args.stockfish, skill_level=args.skill, think_time=args.time)
    with ChessGame(chess.BLACK, cfg) as game:
        print("RoboChess — you are White. Type a move (e2e4 / Nf3 / 'knight to f3'), or 'quit'.\n")
        while not game.board.is_game_over():
            print(game.board.unicode(invert_color=True, borders=False), "\n")
            if game.robot_to_move:
                mv = game.best_robot_move()
                print("🤖", describe_move(game.board, mv))
                for action in plan_move(game.board, mv):
                    print("   ", action)
                    if arm:
                        arm.pick(action.pick, action.piece)
                        arm.place(action.place, action.piece)
                game.push_robot(mv)
            else:
                text = input("you> ")
                if text.strip().lower() in ("quit", "exit", "q"):
                    break
                mv = read_human_move(game.board, text)
                if mv:
                    game.push_human(mv)
            print(" ", game.status())
        print("\nFinal:", game.status(), "\nPGN moves:", game.board.move_stack)


if __name__ == "__main__":
    main()
