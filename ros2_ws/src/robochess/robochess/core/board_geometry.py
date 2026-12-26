"""Square name -> 3D position in the TM5 robot base frame.

Calibration: jog the TCP (gripper tip) to the CENTRE of squares a1, h1 and a8
and record the X/Y/Z shown in TMflow (base frame, mm). Every other square is
interpolated from those three points, so the board may be rotated/tilted
arbitrarily relative to the robot.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Tuple

import chess
import yaml

Vec3 = Tuple[float, float, float]


def _add(a, b): return tuple(x + y for x, y in zip(a, b))
def _sub(a, b): return tuple(x - y for x, y in zip(a, b))
def _mul(a, k): return tuple(x * k for x in a)


@dataclass
class BoardGeometry:
    a1: Vec3
    h1: Vec3
    a8: Vec3
    graveyard: Vec3                     # drop point for captured pieces
    reserve: Vec3                       # where a spare queen waits for promotions
    safe_height: float = 120.0          # mm above board surface for travel moves
    grasp_height: Dict[str, float] = field(default_factory=lambda: {
        # mm above board surface where the gripper closes, per piece type
        "p": 20.0, "n": 25.0, "b": 28.0, "r": 22.0, "q": 32.0, "k": 35.0})
    # Rotation of the tool around Z, plus fixed RX/RY for a top-down grasp (deg)
    tool_rpy: Vec3 = (180.0, 0.0, 90.0)
    # Folding boards have a seam between ranks 4 and 5: extra distance along the rank direction (mm)
    seam_mm: float = 0.0

    @classmethod
    def from_yaml(cls, path: str | Path) -> "BoardGeometry":
        data = yaml.safe_load(Path(path).read_text())
        b = data["board"]
        return cls(
            a1=tuple(b["a1"]), h1=tuple(b["h1"]), a8=tuple(b["a8"]),
            graveyard=tuple(b["graveyard"]), reserve=tuple(b["reserve"]),
            safe_height=b.get("safe_height", 120.0),
            grasp_height=b.get("grasp_height", cls.__dataclass_fields__["grasp_height"].default_factory()),
            tool_rpy=tuple(b.get("tool_rpy", (180.0, 0.0, 90.0))),
            seam_mm=float(b.get("seam_mm", 0.0)),
        )

    @property
    def square_size(self) -> float:
        d = _sub(self.h1, self.a1)
        return (sum(x * x for x in d) ** 0.5) / 7.0

    def square_center(self, square: str | int) -> Vec3:
        """Centre of a square in the robot frame. a1, h1 and a8 are measured square centres;
        ranks 5-8 sit `seam_mm` further out because of the folding seam."""
        sq = chess.parse_square(square) if isinstance(square, str) else square
        f, r = chess.square_file(sq), chess.square_rank(sq)
        total = _sub(self.a8, self.a1)
        length = sum(x * x for x in total) ** 0.5 or 1.0
        seam = _mul(total, self.seam_mm / length)                  # seam offset vector along the rank direction
        file_step = _mul(_sub(self.h1, self.a1), 1 / 7)
        rank_step = _mul(_sub(total, seam), 1 / 7)
        c = _add(_add(self.a1, _mul(file_step, f)), _mul(rank_step, r))
        return _add(c, seam) if r >= 4 else c

    def location(self, name: str) -> Vec3:
        """Resolve a PickPlace location ('e4', 'graveyard', 'reserve')."""
        if name == "graveyard":
            return self.graveyard
        if name == "reserve":
            return self.reserve
        return self.square_center(name)
