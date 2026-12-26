from pathlib import Path

import pytest

from robochess.core.board_geometry import BoardGeometry

REPO = Path(__file__).resolve().parents[1]
YAML = REPO / "ros2_ws" / "src" / "robochess" / "config" / "board.yaml"
PHOTO = REPO / "captures" / "tmcam_20261207_122002.jpg"


def test_seam_widens_gap_between_rank_4_and_5():
    g = BoardGeometry.from_yaml(YAML)
    g.seam_mm = 4.0
    d = lambda p, q: sum((x - y) ** 2 for x, y in zip(g.square_center(p), g.square_center(q))) ** 0.5
    assert d("e5", "e4") - d("e4", "e3") == pytest.approx(4.0, abs=1e-6)
    assert g.square_center("a8") == pytest.approx(g.a8)


@pytest.mark.skipif(not PHOTO.exists(), reason="reference photo not available")
def test_reference_photo_finds_board(capsys):
    from robochess import auto_calibrate
    assert auto_calibrate.calibrate(PHOTO, write=False) == 0
    assert "board found" in capsys.readouterr().out
