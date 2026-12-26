"""The real TM5 as the game's arm: careful pick/place, return to the photo pose, scan the board.

Used by `python3 -m robochess.server --real-arm`. Needs tm_driver, `make camera` and the TMflow
project (Listen1 <-> Vision loop) running. Motion rules learned on 2026-12-15:
  * straight up to the travel height before any sideways move (queen/king are taller than a held pawn)
  * slow vertical moves near the pieces, normal speed in free air
  * only piece types whose grasp height has been measured are moved
"""
from __future__ import annotations

import threading

import chess
import cv2
import rclpy
from rclpy.node import Node

from .core.board_geometry import BoardGeometry
from .core.grasp_planner import GraspBlocked, best_wrist
from .hover_test import project_speed, tool_now
from .take_photo import go_to_photo_pose, photo
from .tm_arm import TMArm
from .vision.board_finder import BoardNotFound
from .vision.occupancy import read_board

LIFT_MM = 50.0
SLOT_RING_MM = 34.0      # drop slots on a plate: the centre plus a ring of six around it
PLATE_SLOTS = 7
PLATE_INNER_R_MM = 55.0   # dish floor radius (rim at ~58 mm): fingertips must stay inside it


def plate_slots(n_used: int, graveyard, reserve):
    """(x, y, plate_xyz, neighbours_xy) for the next free drop slot: the graveyard plate first (centre,
    then a ring of six), then the ring of the reserve plate (its centre stays free for the spare queen)."""
    import math
    ring = [(SLOT_RING_MM * math.cos(math.radians(60 * i + 30)),
             SLOT_RING_MM * math.sin(math.radians(60 * i + 30))) for i in range(6)]
    offs = [(0.0, 0.0)] + ring
    if n_used < PLATE_SLOTS:
        plate, taken = graveyard, offs[:n_used]
        dx, dy = offs[n_used]
    elif n_used < PLATE_SLOTS + 6:
        plate, taken = reserve, ring[:n_used - PLATE_SLOTS]
        dx, dy = ring[n_used - PLATE_SLOTS]
    else:
        raise ArmError("both plates are full - please empty the graveyard plates")
    return plate[0] + dx, plate[1] + dy, plate, [(plate[0] + a, plate[1] + b) for a, b in taken]


def drop_wrist(x, y, neighbours, base_rz, plate_xy=None):
    """Wrist angle whose fingers/screws stay furthest from the pieces already lying on the plate."""
    import math
    best, best_c = base_rz, -1e9
    for k in range(0, 180, 5):
        rz = 43.0 + k
        u = (math.cos(math.radians(rz)), math.sin(math.radians(rz)))
        c = 1e9
        for nx, ny in neighbours:
            du, dv = (nx - x) * u[0] + (ny - y) * u[1], -(nx - x) * u[1] + (ny - y) * u[0]
            pad = math.hypot(max(abs(du) - 20.0, 0.0), max(abs(dv) - 12.0, 0.0)) if abs(du) > 15.5 else 0.0
            c = min(c, pad - 13.0, math.hypot(abs(du) - 20.0, dv) - 18.0)
        if plate_xy is not None:                          # fingertips (open 31 mm, 4 mm thick) must not reach the dish rim
            for sgn in (-1, 1):
                for r_u in (15.5, 20.0):
                    tx, ty = x + sgn * r_u * u[0], y + sgn * r_u * u[1]
                    c = min(c, PLATE_INNER_R_MM - math.hypot(tx - plate_xy[0], ty - plate_xy[1]))
        key = c - 0.01 * abs(rz - base_rz)
        if key > best_c:
            best, best_c = rz, key
    return best


class ArmError(RuntimeError):
    pass


class RealArm(TMArm):
    def __init__(self, geometry: BoardGeometry, speed_pct: float = 30.0, descend_mm_s: float = 30.0,
                 verified_pieces: str = "prbqkn", allow_unverified_wrist: bool = False):
        if not rclpy.ok():
            rclpy.init()
        node = Node("robochess_game_arm")
        ps = project_speed(node)
        eff = min(speed_pct, ps)
        super().__init__(geometry, node,
                         ptp_speed_pct=max(1, min(100, round(eff * 100 / ps))),
                         line_speed_mm_s=max(5, min(1000, round(eff / 100 * 250 * 100 / ps))))
        self._ps = ps
        self.slow_cmd = max(2, min(1000, round(descend_mm_s * 100 / ps)))
        self.verified = set(verified_pieces)
        self.allow_unverified_wrist = allow_unverified_wrist
        self.board: chess.Board | None = None            # working copy of the position during a robot turn
        self._rz = geometry.tool_rpy[2]
        self._cur_rz = None                              # wrist angle the arm is actually at (None = unknown, e.g. at the photo pose)
        self._held_grasp = None
        self.last_look = None                            # (image, board fit) of the latest scan
        self._dropped = 0                                # drops so far when no board copy is available
        self.lock = threading.RLock()                    # HTTP threads and the robot thread share the node
        self.effective_speed = eff

    # ---- helpers ----
    def set_board(self, board: chess.Board) -> None:
        """Position the next robot actions start from (the planner looks at the neighbours)."""
        self.board = board.copy()

    def _rpy(self):
        r = self.geo.tool_rpy
        return (r[0], r[1], self._rz)

    def _sq(self, location: str):
        try:
            return chess.parse_square(location)
        except ValueError:
            return None                                  # graveyard / reserve

    def _carry_speed(self, eff_pct: float | None) -> None:
        """Scale the travel speed while holding a piece (None = back to the normal speed)."""
        eff = self.effective_speed if eff_pct is None else min(eff_pct, self.effective_speed)
        self.ptp_speed = max(1, min(100, round(eff * 100 / self._ps)))
        self.line_speed = max(5, min(1000, round(eff / 100 * 250 * 100 / self._ps)))

    def _at(self, location: str, h: float):
        c = self.geo.location(location)
        return (c[0], c[1], c[2] + h)

    def _slow_line(self, target) -> None:
        fast = self.line_speed
        self.line_speed = self.slow_cmd
        try:
            self.move_to(target, self._rpy(), linear=True)
        finally:
            self.line_speed = fast

    def _to_above(self, location: str) -> None:
        """Rise straight up to travel height with the CURRENT wrist angle (so a low gripper never swings
        into its neighbours), then fly over `location` turning to the new angle in free air."""
        r = self.geo.tool_rpy
        safe = self.geo.safe_height
        tip = tool_now(self.node)
        target = self._at(location, safe)
        if tip[2] < target[2] - 1.0:
            cur = self._cur_rz if self._cur_rz is not None else self._rz
            self.move_to((tip[0], tip[1], target[2]), (r[0], r[1], cur), linear=True)
        self.move_to(target, self._rpy(), linear=True)
        self._cur_rz = self._rz

    def _place_xy(self, x: float, y: float, z: float, h: float) -> None:
        """Lower to (x, y) on a plate, let go, climb straight out."""
        safe = self.geo.safe_height
        tip = tool_now(self.node)
        r = self.geo.tool_rpy
        if tip[2] < z + safe - 1.0:
            cur = self._cur_rz if self._cur_rz is not None else self._rz
            self.move_to((tip[0], tip[1], z + safe), (r[0], r[1], cur), linear=True)
        self.move_to((x, y, z + safe), self._rpy(), linear=True)
        self._cur_rz = self._rz
        self._slow_line((x, y, z + h + 2.0))
        self.gripper(close=False)
        self._carry_speed(None)
        self._slow_line((x, y, z + h + LIFT_MM))
        self.move_to((x, y, z + safe), self._rpy(), linear=True)

    # ---- Arm interface ----
    def pick(self, location: str, piece: str) -> None:
        with self.lock:
            if piece.lower() not in self.verified:
                raise ArmError(f"grasp height for '{piece.lower()}' is not calibrated yet")
            sq, h = self._sq(location), self.geo.grasp_height[piece.lower()]
            if sq is not None and self.board is not None:
                try:
                    self._rz, h, gap = best_wrist(self.board, sq, piece)
                except GraspBlocked as e:
                    raise ArmError(str(e)) from e
                self.board.remove_piece_at(sq)
            else:
                self._rz = self.geo.tool_rpy[2]
            self._held_grasp = h
            self.gripper(close=False)
            self._to_above(location)
            self._slow_line(self._at(location, h))
            self.gripper(close=True)
            if piece.lower() == "n":                      # a knight is gripped by its head: carry it gently (dropped at 30 %)
                self._carry_speed(15.0)
            self._slow_line(self._at(location, h + LIFT_MM))
            self.move_to(self._at(location, self.geo.safe_height), self._rpy(), linear=True)

    def place(self, location: str, piece: str) -> None:
        with self.lock:
            h = self._held_grasp if self._held_grasp is not None else self.geo.grasp_height[piece.lower()]
            sq = self._sq(location)
            if location == "graveyard":                   # an empty spot on the plates, never on top of a captured piece
                used = (32 - len(self.board.piece_map())) - 1 if self.board is not None else self._dropped
                x, y, plate, nb = plate_slots(max(0, used), self.geo.graveyard, self.geo.reserve)
                self._dropped += 1
                self._rz = drop_wrist(x, y, nb, self.geo.tool_rpy[2], plate[:2])
                self._place_xy(x, y, plate[2], h)
                return
            if sq is not None and self.board is not None:
                try:
                    self._rz, _, gap = best_wrist(self.board, sq, piece, tips=[h])
                except GraspBlocked as e:
                    raise ArmError(str(e)) from e
                self.board.set_piece_at(sq, chess.Piece.from_symbol(piece))
            self._to_above(location)
            self._slow_line(self._at(location, h + 2.0))
            self.gripper(close=False)
            self._carry_speed(None)
            self._slow_line(self._at(location, h + LIFT_MM))
            self.move_to(self._at(location, self.geo.safe_height), self._rpy(), linear=True)

    def home(self) -> None:
        """After a move the arm waits at the photo pose, out of the camera's way."""
        with self.lock:
            go_to_photo_pose(self, self.node, self.geo)
            self._cur_rz = None

    # ---- camera ----
    def scan(self, expected: chess.Board | None = None) -> dict[int, str | None]:
        """Photograph the board and return {square: 'w' | 'b' | None} for all 64 squares."""
        with self.lock:
            go_to_photo_pose(self, self.node, self.geo)
            path = photo(self, self.node)
            try:
                prior = None if expected is None else {chess.square_name(q): ("W" if pc.color else "B")
                                                        for q, pc in expected.piece_map().items()}
                img = cv2.imread(str(path))
                occ, fit = read_board(img, prior, return_fit=True)
                self.last_look = (img, fit)
            except BoardNotFound as e:
                raise ArmError(f"can't see the board: {e}") from e
        colour = {"W": "w", "B": "b"}
        return {sq: colour.get(occ.get(chess.square_name(sq))) for sq in chess.SQUARES}
