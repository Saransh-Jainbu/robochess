"""Spoken move -> legal chess.Move (Voice Mode).

Takes the raw text from Vosk / Whisper ("knight to f3", "e two to e four",
"castle kingside", "queen takes d5", "night to f three") and resolves it against
the current board's legal moves. Returns candidates so the caller can ask for
clarification when a phrase is ambiguous.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

import chess

PIECE_WORDS = {
    "pawn": chess.PAWN, "pawns": chess.PAWN, "porn": chess.PAWN, "upon": chess.PAWN,
    "knight": chess.KNIGHT, "night": chess.KNIGHT, "nite": chess.KNIGHT, "horse": chess.KNIGHT,
    "bishop": chess.BISHOP,
    "rook": chess.ROOK, "rock": chess.ROOK, "castle": None,  # 'castle' handled separately
    "queen": chess.QUEEN,
    "king": chess.KING,
}

FILE_WORDS = {
    "a": "a", "ay": "a", "alpha": "a",
    "b": "b", "be": "b", "bee": "b", "bravo": "b",
    "c": "c", "see": "c", "sea": "c", "charlie": "c",
    "d": "d", "dee": "d", "delta": "d",
    "e": "e", "ee": "e", "echo": "e",
    "f": "f", "ef": "f", "eff": "f", "foxtrot": "f",
    "g": "g", "gee": "g", "golf": "g",
    "h": "h", "aitch": "h", "hotel": "h",
}

RANK_WORDS = {
    "1": "1", "one": "1", "won": "1",
    "2": "2", "two": "2", "too": "2",
    "3": "3", "three": "3", "tree": "3",
    "4": "4", "four": "4", "for": "4",
    "5": "5", "five": "5",
    "6": "6", "six": "6",
    "7": "7", "seven": "7",
    "8": "8", "eight": "8", "ate": "8",
}

PROMO_WORDS = {"queen": chess.QUEEN, "rook": chess.ROOK, "bishop": chess.BISHOP,
               "knight": chess.KNIGHT, "night": chess.KNIGHT}


@dataclass
class ParseResult:
    move: Optional[chess.Move]
    candidates: List[chess.Move]
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.move is not None


def _tokens(text: str) -> List[str]:
    text = text.lower()
    # split glued squares like "e4" / "f3" into "e 4" so homophone tables apply uniformly
    text = re.sub(r"(?<![a-z])([a-h])([1-8])", r"\1 \2", text)
    return re.findall(r"[a-z]+|\d", text)


def _extract_squares(tokens: List[str]) -> List[tuple]:
    """Return [(square, token_index_after_square), ...]."""
    squares = []
    i = 0
    while i < len(tokens) - 1:
        f = FILE_WORDS.get(tokens[i])
        r = RANK_WORDS.get(tokens[i + 1])
        if f and r:
            squares.append((chess.parse_square(f + r), i + 2))
            i += 2
        else:
            i += 1
    return squares


def looks_like_move(text: str) -> bool:
    """Is this plausibly a move attempt (as opposed to noise, a cough, "thank you")?"""
    t = set(_tokens(text))
    return bool(t & (set(FILE_WORDS) | set(RANK_WORDS) | set(PIECE_WORDS) | {"castle", "castles", "castling"}))


def _san_guess(text: str, board: chess.Board) -> Optional[chess.Move]:
    """Whisper often writes standard notation: "Nf3", "Qxd5", "O-O", "exd5"."""
    t = re.sub(r"[^A-Za-z0-9-]", "", text)
    for cand in (t, t.capitalize(), t[:1].upper() + t[1:]):
        try:
            return board.parse_san(cand)
        except ValueError:
            continue
    return None


def parse_spoken_move(text: str, board: chess.Board) -> ParseResult:
    res = _parse_words(text, board)
    if not res.ok and not res.candidates:
        mv = _san_guess(text, board)
        if mv is not None:
            return ParseResult(mv, [mv], "ok")
    return res


def _parse_words(text: str, board: chess.Board) -> ParseResult:
    tokens = _tokens(text)
    legal = list(board.legal_moves)
    joined = " ".join(tokens)

    # Castling
    if "castle" in tokens or "castles" in tokens or "castling" in tokens:
        long_ = any(w in tokens for w in ("queenside", "long")) or "queen side" in joined
        short = any(w in tokens for w in ("kingside", "short")) or "king side" in joined
        cands = [m for m in legal if board.is_castling(m)]
        if long_:
            cands = [m for m in cands if board.is_queenside_castling(m)]
        elif short:
            cands = [m for m in cands if board.is_kingside_castling(m)]
        return _finish(cands, text)

    found = _extract_squares(tokens)
    if not found:
        return ParseResult(None, [], f"Couldn't hear a square in '{text}'")
    squares = [sq for sq, _ in found]
    after_last_square = found[-1][1]

    # Piece words before the destination name the mover; after it, the promotion.
    piece_type = None
    promotion = None
    for idx, t in enumerate(tokens):
        if PIECE_WORDS.get(t) is None:
            continue
        if idx >= after_last_square:
            promotion = PROMO_WORDS.get(t, promotion)
        elif piece_type is None:
            piece_type = PIECE_WORDS[t]

    to_sq = squares[-1]
    from_sq = squares[0] if len(squares) >= 2 else None

    cands = [m for m in legal if m.to_square == to_sq]
    if from_sq is not None:
        cands = [m for m in cands if m.from_square == from_sq]
    if piece_type is not None:
        cands = [m for m in cands if board.piece_type_at(m.from_square) == piece_type]
    elif from_sq is None:
        # bare "e4" means a pawn move in normal chess speech, unless no pawn can go there
        pawn = [m for m in cands if board.piece_type_at(m.from_square) == chess.PAWN]
        cands = pawn or cands
    if "takes" in tokens or "captures" in tokens or "x" in tokens:
        cands = [m for m in cands if board.is_capture(m)] or cands

    # Promotion: default to queen unless another piece was named
    if cands and any(m.promotion for m in cands):
        want = promotion or chess.QUEEN
        cands = [m for m in cands if m.promotion == want]

    return _finish(cands, text)


def _finish(cands: List[chess.Move], text: str) -> ParseResult:
    if len(cands) == 1:
        return ParseResult(cands[0], cands, "ok")
    if not cands:
        return ParseResult(None, [], f"No legal move matches '{text}'")
    return ParseResult(None, cands,
                       "Ambiguous — did you mean " +
                       " or ".join(m.uci() for m in cands) + "?")
