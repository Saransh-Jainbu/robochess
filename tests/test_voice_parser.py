

def test_whisper_style_text_is_understood():
    import chess
    from robochess.core.voice_parser import parse_spoken_move, looks_like_move
    b = chess.Board()
    assert parse_spoken_move("Pawn e2 to e4.", b).move == chess.Move.from_uci("e2e4")
    assert parse_spoken_move("Knight g1 to f3.", b).move == chess.Move.from_uci("g1f3")
    assert parse_spoken_move("Nf3", b).move == chess.Move.from_uci("g1f3")
    assert parse_spoken_move("e2e4", b).move == chess.Move.from_uci("e2e4")
    assert looks_like_move("Knight to f3") and not looks_like_move("Thank you.")
