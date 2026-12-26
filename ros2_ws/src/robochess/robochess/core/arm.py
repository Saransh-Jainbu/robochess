"""Arm abstraction: the game loop talks to `Arm`, never to the TM driver directly.

- `DryRunArm` prints the motion it *would* do — use it until calibration is done.
- The real TM5 implementation lives in `robochess/tm_arm.py` (ROS 2, tm_driver),
  so this module stays importable on machines without ROS.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List

from .board_geometry import BoardGeometry, Vec3
from .move_planner import PickPlace


class Arm(ABC):
    def __init__(self, geometry: BoardGeometry):
        self.geo = geometry

    # --- primitives every backend must implement ---
    @abstractmethod
    def move_to(self, xyz: Vec3, rpy: Vec3, linear: bool = False) -> None: ...

    @abstractmethod
    def gripper(self, close: bool) -> None: ...

    @abstractmethod
    def home(self) -> None: ...

    # --- shared pick/place logic ---
    def _above(self, p: Vec3, h: float) -> Vec3:
        # TODO(calibration): assumes board normal == base +Z. Fine for a flat table.
        return (p[0], p[1], p[2] + h)

    def pick(self, location: str, piece: str) -> None:
        p = self.geo.location(location)
        h = self.geo.grasp_height[piece.lower()]
        rpy = self.geo.tool_rpy
        self.gripper(close=False)
        self.move_to(self._above(p, self.geo.safe_height), rpy)
        self.move_to(self._above(p, h), rpy, linear=True)
        self.gripper(close=True)
        self.move_to(self._above(p, self.geo.safe_height), rpy, linear=True)

    def place(self, location: str, piece: str) -> None:
        p = self.geo.location(location)
        h = self.geo.grasp_height[piece.lower()]
        rpy = self.geo.tool_rpy
        self.move_to(self._above(p, self.geo.safe_height), rpy)
        self.move_to(self._above(p, h + 2.0), rpy, linear=True)   # +2 mm: don't slam
        self.gripper(close=False)
        self.move_to(self._above(p, self.geo.safe_height), rpy, linear=True)

    def execute(self, actions: List[PickPlace]) -> None:
        for a in actions:
            self.pick(a.pick, a.piece)
            self.place(a.place, a.piece)
        self.home()


class DryRunArm(Arm):
    def __init__(self, geometry: BoardGeometry, verbose: bool = True):
        super().__init__(geometry)
        self.verbose = verbose
        self.log: List[str] = []

    def _emit(self, s: str) -> None:
        self.log.append(s)
        if self.verbose:
            print("   [arm]", s)

    def move_to(self, xyz, rpy, linear=False):
        kind = "LIN" if linear else "PTP"
        self._emit(f"{kind} x={xyz[0]:.1f} y={xyz[1]:.1f} z={xyz[2]:.1f}")

    def gripper(self, close):
        self._emit("gripper CLOSE" if close else "gripper OPEN")

    def home(self):
        self._emit("HOME")
