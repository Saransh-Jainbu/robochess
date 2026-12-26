import chess
import pytest

from robochess.core.grasp_planner import GraspBlocked, plan_grasp


def test_start_position_pawns_use_the_normal_grasp():
    b = chess.Board()
    for sq in ("c2", "d2", "e2", "a2", "h2"):
        p = plan_grasp(b, chess.parse_square(sq), "p")
        assert (p.rz_deg, p.grasp_mm) == (133.0, 15.0)


def test_rook_next_to_queen_uses_the_rank_wrist_at_23_mm():
    b = chess.Board()
    b.set_piece_at(chess.B1, chess.Piece(chess.QUEEN, chess.WHITE))
    p = plan_grasp(b, chess.A1, "r")                  # file axis blocked by the 44 mm queen; rank axis: pawn a2 25 mm
    assert p.rz_deg == 43.0 and p.grasp_mm == pytest.approx(23.0)


def test_unverified_wrist_is_refused_without_the_flag():
    from robochess.core.grasp_planner import GripperModel
    b = chess.Board()
    b.set_piece_at(chess.B1, chess.Piece(chess.QUEEN, chess.WHITE))
    with pytest.raises(GraspBlocked) as e:
        plan_grasp(b, chess.A1, "r", model=GripperModel(verified_angles=(133.0,)))
    assert "not verified" in str(e.value)


def test_rook_beside_a_lower_piece_is_fine_on_the_file_axis():
    b = chess.Board()
    b.set_piece_at(chess.B1, chess.Piece(chess.BISHOP, chess.WHITE))    # 34 mm: screws at 17+15=32 -> raise to 22
    p = plan_grasp(b, chess.A1, "r")
    assert p.rz_deg == 133.0 and p.grasp_mm == pytest.approx(23.0)


def test_queen_on_d1_uses_the_rank_wrist():
    p = plan_grasp(chess.Board(), chess.D1, "q")      # bishop + king beside it on the files: use the rank wrist
    assert p.rz_deg == 43.0 and p.grasp_mm == pytest.approx(26.0)


def test_a_piece_in_the_open_uses_its_default_height():
    b = chess.Board.empty()
    b.set_piece_at(chess.E4, chess.Piece(chess.KNIGHT, chess.WHITE))
    assert plan_grasp(b, chess.E4, "n").grasp_mm == 21.0


def test_placing_checks_the_target_neighbours_at_the_height_the_piece_was_held():
    from robochess.core.grasp_planner import plan_place
    b = chess.Board.empty()
    b.set_piece_at(chess.E1, chess.Piece(chess.KING, chess.WHITE))     # 49 mm king
    assert plan_place(b, chess.F4, "p", 15.0).rz_deg == 133.0           # nothing beside f4
    assert plan_place(b, chess.D1, "p", 15.0).rz_deg == 43.0            # king beside d1 on the files: turn the wrist
    b.set_piece_at(chess.D2, chess.Piece(chess.QUEEN, chess.WHITE))     # ... but now a queen on d2 blocks the rank axis too
    with pytest.raises(GraspBlocked):
        plan_place(b, chess.D1, "p", 15.0)


def test_angle_search_reproduces_the_lab_results():
    from robochess.core.grasp_planner import best_wrist
    b = chess.Board()
    rz, tip, gap = best_wrist(b, chess.E2, "p")                          # start position pawn: file wrist, tested 15 mm
    assert rz == pytest.approx(133.0) and tip == 15.0 and gap >= 3.0
    b.set_piece_at(chess.B1, chess.Piece(chess.QUEEN, chess.WHITE))
    rz, tip, gap = best_wrist(b, chess.A1, "r")                          # jammed at 133, picked at 43
    assert rz == pytest.approx(43.0) and gap >= 3.0


def test_angle_search_refuses_a_piece_ringed_by_tall_pieces():
    from robochess.core.grasp_planner import best_wrist
    b = chess.Board()
    b.set_piece_at(chess.C2, chess.Piece(chess.QUEEN, chess.WHITE))
    b.set_piece_at(chess.B1, chess.Piece(chess.KNIGHT, chess.WHITE))
    with pytest.raises(GraspBlocked):
        best_wrist(b, chess.C1, "b")                                     # bishop c1: queen c2, knight b1, queen d1
