"""Game state + Stockfish wrapper.

Pure Python, no ROS dependency, so it can be unit-tested and run from the CLI.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from typing import Optional

import chess
import chess.engine


@dataclass
class EngineConfig:
    path: Optional[str] = None      # None -> look for `stockfish` on PATH
    skill_level: int = 10           # 0 (weak) .. 20 (full strength)
    think_time: float = 0.5         # seconds per move
    random_fallback: bool = False   # no Stockfish? play random legal moves (UI testing only)


class ChessGame:
    """Holds the authoritative board and asks Stockfish for robot moves."""

    def __init__(self, robot_color: chess.Color = chess.BLACK,
                 engine_cfg: EngineConfig | None = None,
                 fen: str | None = None):
        self.board = chess.Board(fen) if fen else chess.Board()
        self.robot_color = robot_color
        self.engine_cfg = engine_cfg or EngineConfig()
        self._engine: Optional[chess.engine.SimpleEngine] = None
        self.last_eval: Optional[dict] = None   # {"cp": int|None, "mate": int|None}, White's view

    # ---------- engine lifecycle ----------
    def start_engine(self) -> None:
        # Ubuntu's apt package installs to /usr/games, which isn't always on PATH
        path = self.engine_cfg.path or shutil.which("stockfish") or shutil.which(
            "stockfish", path="/usr/games:/usr/local/games")
        if not path and self.engine_cfg.random_fallback:
            return
        if not path:
            raise FileNotFoundError(
                "Stockfish not found. Install it: sudo apt install stockfish")
        self._engine = chess.engine.SimpleEngine.popen_uci(path)
        self._engine.configure({"Skill Level": self.engine_cfg.skill_level})

    def close(self) -> None:
        if self._engine:
            self._engine.quit()
            self._engine = None

    def __enter__(self):
        self.start_engine()
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------- game logic ----------
    @property
    def engine_name(self) -> str:
        if self._engine:
            return self._engine.id.get("name", "stockfish")
        return "random (Stockfish not installed)" if self.engine_cfg.random_fallback else "none"

    @property
    def robot_to_move(self) -> bool:
        return self.board.turn == self.robot_color and not self.board.is_game_over()

    def is_legal(self, move: chess.Move) -> bool:
        return move in self.board.legal_moves

    def push_human(self, move: chess.Move) -> None:
        if self.board.turn == self.robot_color:
            raise ValueError("It is the robot's turn, not the human's")
        if not self.is_legal(move):
            raise ValueError(f"Illegal move: {move.uci()}")
        self.board.push(move)

    def best_robot_move(self) -> chess.Move:
        if self._engine is None:
            if self.engine_cfg.random_fallback:
                import random
                return random.choice(list(self.board.legal_moves))
            raise RuntimeError("Engine not started; call start_engine()")
        result = self._engine.play(
            self.board, chess.engine.Limit(time=self.engine_cfg.think_time),
            info=chess.engine.INFO_SCORE)
        if "score" in result.info:
            self.last_eval = score_to_dict(result.info["score"])
        return result.move

    def analyse(self, think_time: float = 0.3) -> tuple[Optional[chess.Move], Optional[dict]]:
        """Best move + evaluation for the side to move (used for hints / eval bar)."""
        if self._engine is None or self.board.is_game_over():
            return None, None
        info = self._engine.analyse(self.board, chess.engine.Limit(time=think_time))
        pv = info.get("pv") or [None]
        ev = score_to_dict(info["score"]) if "score" in info else None
        return pv[0], ev

    def push_robot(self, move: chess.Move) -> None:
        if not self.is_legal(move):
            raise ValueError(f"Illegal robot move: {move.uci()}")
        self.board.push(move)

    def status(self) -> str:
        if self.board.is_checkmate():
            winner = "White" if self.board.turn == chess.BLACK else "Black"
            return f"Checkmate — {winner} wins"
        if self.board.is_stalemate():
            return "Stalemate — draw"
        if self.board.is_insufficient_material():
            return "Draw — insufficient material"
        if self.board.can_claim_draw():
            return "Draw can be claimed"
        return "Check" if self.board.is_check() else "In progress"


def score_to_dict(score: chess.engine.PovScore) -> dict:
    """Engine score from White's point of view: centipawns, or moves-to-mate."""
    white = score.white()
    return {"cp": white.score(), "mate": white.mate()}


def describe_move(board: chess.Board, move: chess.Move) -> str:
    """Human-friendly sentence for TTS, e.g. 'I play knight from g8 to f6.'

    `board` must be the position BEFORE the move.
    """
    if board.is_castling(move):
        side = "kingside" if chess.square_file(move.to_square) == 6 else "queenside"
        return f"I castle {side}."
    piece = board.piece_at(move.from_square)
    name = chess.piece_name(piece.piece_type) if piece else "piece"
    frm, to = chess.square_name(move.from_square), chess.square_name(move.to_square)
    verb = "takes on" if board.is_capture(move) else "to"
    text = f"I play {name} from {frm} {verb} {to}"
    if move.promotion:
        text += f", promoting to {chess.piece_name(move.promotion)}"
    after = board.copy()
    after.push(move)
    if after.is_checkmate():
        text += ". Checkmate"
    elif after.is_check():
        text += ", check"
    return text + "."
