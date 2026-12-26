"""Chess move -> ordered list of physical pick/place actions for the arm.

This is the bridge between the chess layer (WHAT to move) and the robot layer
(HOW to move). The robot layer only needs to know how to pick from a square and
place onto a square or the graveyard (off-board area for captured pieces).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import chess

GRAVEYARD = "graveyard"   # off-board drop zone for captured pieces
RESERVE = "reserve"       # off-board spot where spare queens wait for promotion


@dataclass(frozen=True)
class PickPlace:
    pick: str              # square name ('e2') or GRAVEYARD/RESERVE
    place: str             # square name or GRAVEYARD
    piece: str             # piece symbol being carried, e.g. 'P', 'n' (for grip height)
    note: str = ""

    def __str__(self) -> str:
        return f"{self.piece}: {self.pick} -> {self.place}" + (f"  ({self.note})" if self.note else "")


def plan_move(board: chess.Board, move: chess.Move) -> List[PickPlace]:
    """Actions to physically realise `move` from position `board` (before the move)."""
    if move not in board.legal_moves:
        raise ValueError(f"illegal move {move.uci()}")
    name = chess.square_name
    mover = board.piece_at(move.from_square)
    actions: List[PickPlace] = []

    # 1. Clear captured piece first, so the destination is free.
    if board.is_en_passant(move):
        cap_sq = chess.square(chess.square_file(move.to_square),
                              chess.square_rank(move.from_square))
        cap = board.piece_at(cap_sq)
        actions.append(PickPlace(name(cap_sq), GRAVEYARD, cap.symbol(), "en passant capture"))
    elif board.is_capture(move):
        cap = board.piece_at(move.to_square)
        actions.append(PickPlace(name(move.to_square), GRAVEYARD, cap.symbol(), "capture"))

    # 2. Castling: king first, then rook.
    if board.is_castling(move):
        rank = chess.square_rank(move.from_square)
        if board.is_kingside_castling(move):
            rook_from, rook_to = chess.square(7, rank), chess.square(5, rank)
        else:
            rook_from, rook_to = chess.square(0, rank), chess.square(3, rank)
        actions.append(PickPlace(name(move.from_square), name(move.to_square), mover.symbol(), "castle king"))
        rook = board.piece_at(rook_from)
        actions.append(PickPlace(name(rook_from), name(rook_to), rook.symbol(), "castle rook"))
        return actions

    # 3. Promotion: remove pawn, bring promoted piece from reserve.
    if move.promotion:
        promo = chess.Piece(move.promotion, mover.color)
        actions.append(PickPlace(name(move.from_square), GRAVEYARD, mover.symbol(), "promoting pawn"))
        actions.append(PickPlace(RESERVE, name(move.to_square), promo.symbol(), "promotion"))
        return actions

    actions.append(PickPlace(name(move.from_square), name(move.to_square), mover.symbol()))
    return actions
