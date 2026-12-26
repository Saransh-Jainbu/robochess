"""Infer the human's move from what the camera sees (vision output -> chess move).

The vision side only has to report, per square, whether it is empty or holds a
white / black piece. We then pick the *legal* move whose resulting position
matches that observation. This handles captures, castling, en passant and
promotion for free, and rejects anything that is not legal.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional

import chess

# Observation per square: True/False occupancy, or 'w'/'b'/None if colour is known.
Occupancy = Dict[chess.Square, bool]
ColorMap = Dict[chess.Square, Optional[str]]


class DetectionStatus(Enum):
    NO_CHANGE = "no_change"         # board looks identical -> human hasn't moved yet
    OK = "ok"                       # exactly one legal move explains the change
    AMBIGUOUS = "ambiguous"         # several legal moves fit (needs colour info / ask)
    INVALID = "invalid"             # change doesn't match any legal move -> pause robot
    OCCLUDED = "occluded"           # too much changed (hand / arm over the board) -> wait


@dataclass
class DetectionResult:
    status: DetectionStatus
    move: Optional[chess.Move] = None
    candidates: List[chess.Move] = None
    changed_squares: List[chess.Square] = None
    confidence: float = 0.0

    def __str__(self) -> str:
        if self.status is DetectionStatus.OK:
            return f"OK {self.move.uci()}"
        names = [chess.square_name(s) for s in (self.changed_squares or [])]
        cands = [m.uci() for m in (self.candidates or [])]
        return f"{self.status.value} changed={names} candidates={cands}"


def board_to_colormap(board: chess.Board) -> ColorMap:
    out: ColorMap = {}
    for sq in chess.SQUARES:
        p = board.piece_at(sq)
        out[sq] = None if p is None else ("w" if p.color == chess.WHITE else "b")
    return out


def board_to_occupancy(board: chess.Board) -> Occupancy:
    return {sq: board.piece_at(sq) is not None for sq in chess.SQUARES}


def _matches(expected: ColorMap, observed: Dict[chess.Square, object], use_color: bool) -> bool:
    for sq in chess.SQUARES:
        e = expected[sq]
        o = observed[sq]
        if use_color:
            if e != o:
                return False
        elif (e is not None) != bool(o):
            return False
    return True


def detect_move(board: chess.Board, observed: Dict[chess.Square, object]) -> DetectionResult:
    """Find the legal move from `board` that produces `observed`.

    `observed` maps every square to either a bool (occupied?) or 'w'/'b'/None.
    Colour info is strongly preferred: with occupancy only, captures by the same
    piece onto different squares are indistinguishable.
    """
    if len(observed) != 64:
        raise ValueError("observation must cover all 64 squares")
    use_color = any(isinstance(v, str) for v in observed.values())

    before = board_to_colormap(board)
    if use_color:
        changed = [sq for sq in chess.SQUARES if before[sq] != observed[sq]]
    else:
        changed = [sq for sq in chess.SQUARES
                   if (before[sq] is not None) != bool(observed[sq])]

    if not changed:
        return DetectionResult(DetectionStatus.NO_CHANGE, candidates=[], changed_squares=[])

    candidates = []
    for mv in board.legal_moves:
        board.push(mv)
        if _matches(board_to_colormap(board), observed, use_color):
            candidates.append(mv)
        board.pop()

    # Promotions differ only in piece type, which the camera can't see:
    # collapse them and default to queen.
    if candidates and all(m.promotion for m in candidates) and \
            len({(m.from_square, m.to_square) for m in candidates}) == 1:
        candidates = [m for m in candidates if m.promotion == chess.QUEEN] or candidates[:1]

    if len(candidates) == 1:
        return DetectionResult(DetectionStatus.OK, candidates[0], candidates, changed)
    if candidates:
        return DetectionResult(DetectionStatus.AMBIGUOUS, None, candidates, changed)
    return DetectionResult(DetectionStatus.INVALID, None, [], changed)


# ---------------------------------------------------------------------------
# Video-based detection: per-square "how much did it change" scores -> legal move
# ---------------------------------------------------------------------------

def affected_squares(board: chess.Board, move: chess.Move) -> set:
    """Every square whose contents change when `move` is played from `board`."""
    squares = {move.from_square, move.to_square}
    if board.is_castling(move):
        rank = chess.square_rank(move.from_square)
        if board.is_kingside_castling(move):
            squares |= {chess.square(7, rank), chess.square(5, rank)}
        else:
            squares |= {chess.square(0, rank), chess.square(3, rank)}
    elif board.is_en_passant(move):
        squares.add(chess.square(chess.square_file(move.to_square), chess.square_rank(move.from_square)))
    return squares


def match_move_from_changes(board: chess.Board, scores, threshold: float = 0.18,
                            margin: float = 0.06, max_changed: int = 6) -> DetectionResult:
    """Pick the legal move that best explains which squares changed.

    `scores[sq]` (0..1) is how much square `sq` changed between two still camera
    frames. A move fits when all of its squares changed and nothing else did:
        fit(move) = min(score inside its squares) - max(score outside them)
    No colour classification is needed: legality does the rest (captures,
    castling, en passant, promotion all fall out of affected_squares()).
    """
    changed = [sq for sq in chess.SQUARES if scores[sq] > threshold]
    if not changed:
        return DetectionResult(DetectionStatus.NO_CHANGE, candidates=[], changed_squares=[])
    if len(changed) > max_changed:
        return DetectionResult(DetectionStatus.OCCLUDED, candidates=[], changed_squares=changed)

    fits = []
    for mv in board.legal_moves:
        sqs = affected_squares(board, mv)
        inside = min(scores[s] for s in sqs)
        outside = max((scores[s] for s in chess.SQUARES if s not in sqs), default=0.0)
        fits.append((inside - outside, mv))
    fits.sort(key=lambda t: t[0], reverse=True)

    # promotions share squares; the camera can't tell the piece, so keep the queen
    seen, ranked = set(), []
    for fit, mv in fits:
        key = (mv.from_square, mv.to_square)
        if key in seen:
            continue
        if mv.promotion and mv.promotion != chess.QUEEN:
            q = chess.Move(mv.from_square, mv.to_square, chess.QUEEN)
            if q in board.legal_moves:
                mv = q
        seen.add(key)
        ranked.append((fit, mv))

    best_fit, best = ranked[0]
    second_fit = ranked[1][0] if len(ranked) > 1 else -1.0
    if best_fit > threshold * 0.5 and best_fit - second_fit > margin:
        return DetectionResult(DetectionStatus.OK, best, [best], changed, confidence=best_fit - second_fit)
    if best_fit > threshold * 0.5:
        close = [mv for fit, mv in ranked if best_fit - fit <= margin]
        return DetectionResult(DetectionStatus.AMBIGUOUS, None, close, changed, confidence=0.0)
    return DetectionResult(DetectionStatus.INVALID, None, [], changed, confidence=0.0)


def expected_changes(fen_from: str, fen_to: str) -> set:
    """Squares whose piece differs between two positions (e.g. after the robot's move)."""
    a, b = chess.Board(fen_from), chess.Board(fen_to)
    return {sq for sq in chess.SQUARES if a.piece_at(sq) != b.piece_at(sq)}
