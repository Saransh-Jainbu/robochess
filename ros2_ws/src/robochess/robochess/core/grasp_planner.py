"""Collision-aware grasp planning: which wrist angle and fingertip height can pick a piece here?

Gripper facts (measured 2026-12-15):
  * the two screws beside the gripper sit 15 mm ABOVE the fingertips, along the finger-closing axis;
  * the fingers open 31 mm: their outer faces reach almost into the neighbouring squares, so
    the fingertips must stay above the neighbours' bases (they always do at our grasp heights);
  * diagonal neighbours did not matter (queen on d1 next to a pawn picked on c2 at 15 mm).

Rule: along the finger axis, each neighbour must be lower than (fingertip + SCREW_MM - MARGIN_MM).
The fingertip must also hold the piece on its body, so grasp <= piece height - HOLD_MM.

Wrist angles: 133 deg = fingers close along the files, 43 deg = along the ranks; both verified in the lab
(rook on a1 beside queen b1 picked with 43 deg at 23 mm).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import chess

PIECE_MM = {"p": 25.0, "r": 29.0, "b": 34.0, "n": 35.0, "q": 44.0, "k": 49.0}
SCREW_MM = 15.0          # screws above the fingertips
MARGIN_MM = 3.0          # clearance wanted between a screw and a neighbour's head
HOLD_MM = 6.0            # the fingers must keep at least this much of the piece below the tips (rook: 23 mm of 29 verified)
MIN_GRASP_MM = 10.0      # never go lower (scraped at 8 mm)

DEFAULT_GRASP = {"p": 15.0, "n": 21.0, "b": 20.0, "r": 23.0, "q": 26.0, "k": 29.0}   # p, r (23, wrist 43) and b (20, wrist 88) verified
AXIS_OF_RZ = {133.0: "file", 43.0: "rank"}


class GraspBlocked(RuntimeError):
    pass


@dataclass
class GraspPlan:
    rz_deg: float
    grasp_mm: float
    axis: str
    note: str = ""


@dataclass
class GripperModel:
    piece_mm: dict = field(default_factory=lambda: dict(PIECE_MM))
    default_grasp: dict = field(default_factory=lambda: dict(DEFAULT_GRASP))
    screw_mm: float = SCREW_MM
    margin_mm: float = MARGIN_MM
    hold_mm: float = HOLD_MM
    angles: tuple = (133.0, 43.0)                 # preferred first
    verified_angles: tuple = (133.0, 43.0)
    # knights are gripped across their flat sides: fingers along the files (133 deg) for a knight facing up/down the board
    preferred_wrist: dict = field(default_factory=lambda: {"n": (133.0, 15.0)})
    # rank-axis wrist (43 deg): measured 2026-12-15 on rook a1 beside pawn a2 (25 mm): tips at 17 mm collided,
    # 23 mm was clean, so on that axis the tips must reach about the neighbour's top
    rank_axis_below_top_mm: float = 2.0


def _neighbours_on_axis(square: int, axis: str):
    f, r = chess.square_file(square), chess.square_rank(square)
    cells = [(f - 1, r), (f + 1, r)] if axis == "file" else [(f, r - 1), (f, r + 1)]
    return [chess.square(a, b) for a, b in cells if 0 <= a < 8 and 0 <= b < 8]


def plan_grasp(board: chess.Board, square: int, piece_type: str, model: GripperModel | None = None,
               allow_unverified: bool = False) -> GraspPlan:
    """Wrist angle + fingertip height to grip the piece on `square`, or raise GraspBlocked."""
    m = model or GripperModel()
    t = piece_type.lower()
    own = m.piece_mm[t]
    top = own - m.hold_mm                                   # highest allowed fingertip height
    base = m.default_grasp[t]
    reasons, best = [], None
    for rz in m.angles:
        axis = AXIS_OF_RZ[rz]
        need = MIN_GRASP_MM
        blockers = []
        for n in _neighbours_on_axis(square, axis):
            p = board.piece_at(n)
            if p is None:
                continue
            h = m.piece_mm[p.symbol().lower()]
            req = h - m.screw_mm + m.margin_mm
            if axis == "rank":
                req = max(req, h - m.rank_axis_below_top_mm)
            need = max(need, req)
            if req > base:
                blockers.append(f"{chess.square_name(n)} {chess.piece_name(p.piece_type)} ({h:.0f} mm)")
        grasp = max(base, need)
        if grasp > top + 1e-9:
            reasons.append(f"wrist {rz:.0f} deg (fingers along {axis}s): needs the tips at {need:.0f} mm "
                           f"but the piece only allows {top:.0f} mm (" + ", ".join(blockers) + ")")
            continue
        if rz not in m.verified_angles and not allow_unverified:
            reasons.append(f"wrist {rz:.0f} deg would work (tips at {grasp:.0f} mm) but is not verified yet")
            continue
        plan = GraspPlan(rz, grasp, axis, "raised for " + ", ".join(blockers) if blockers else "")
        if best is None or grasp < best.grasp_mm - 1e-9:
            best = plan
    if best is None:
        raise GraspBlocked(f"can't pick {chess.piece_name(chess.PIECE_SYMBOLS.index(t))} on "
                           f"{chess.square_name(square)}: " + "; ".join(reasons))
    return best


def plan_place(board: chess.Board, square: int, piece_type: str, held_grasp_mm: float,
               model: GripperModel | None = None, allow_unverified: bool = False) -> GraspPlan:
    """Wrist angle for putting the held piece down on `square`. The piece goes down until its base
    touches the board, so the fingertips end at the SAME height they gripped it at (+2 mm)."""
    m = model or GripperModel()
    reasons, best = [], None
    for rz in m.angles:
        axis = AXIS_OF_RZ[rz]
        for n in _neighbours_on_axis(square, axis):
            p = board.piece_at(n)
            if p is None:
                continue
            h = m.piece_mm[p.symbol().lower()]
            need = h - m.screw_mm + m.margin_mm
            if axis == "rank":
                need = max(need, h - m.rank_axis_below_top_mm)
            if need > held_grasp_mm + 2.0:
                reasons.append(f"wrist {rz:.0f} deg: {chess.square_name(n)} {chess.piece_name(p.piece_type)} "
                               f"is too tall for tips at {held_grasp_mm:.0f} mm")
                break
        else:
            if rz not in m.verified_angles and not allow_unverified:
                reasons.append(f"wrist {rz:.0f} deg would work but is not verified yet")
                continue
            best = best or GraspPlan(rz, held_grasp_mm, axis)
    if best is None:
        raise GraspBlocked(f"can't put the piece on {chess.square_name(square)}: " + "; ".join(reasons))
    return best


# ---------------------------------------------------------------------------------------------
# Angle search: try every wrist angle and keep the one with the most room around the gripper.
# Footprint (rough, fitted to the lab results of 2026-12-15; tighten it as more picks are verified):
#   pads  : reach PAD_U mm out from the grip centre along the opening, +-PAD_V mm to the sides
#   screws: SCREW_U mm out along the opening, SCREW_R radius, bottom SCREW_MM above the fingertips
# Pieces are cylinders of their head radius.
# ---------------------------------------------------------------------------------------------
import math

PAD_U, PAD_V = 20.0, 12.0
SCREW_U, SCREW_R = 20.0, 5.0
HEAD_R = {"p": 7.5, "r": 11.0, "b": 9.0, "n": 10.0, "q": 12.0, "k": 12.0}
PITCH_MM = 31.5
# wrist angle at which the fingers open along the files (133 deg in the lab), measured from there
AXIS_ZERO_DEG = 133.0


def _clearance(board: chess.Board, square: int, tip_mm: float, rz_deg: float, m: GripperModel) -> float:
    """Smallest gap (mm) between the gripper and any neighbouring piece it could touch; large = safe."""
    a = math.radians(rz_deg - AXIS_ZERO_DEG)
    ux, uy = math.cos(a), math.sin(a)                    # opening direction in board (file, rank) coordinates
    f0, r0 = chess.square_file(square), chess.square_rank(square)
    worst = 1e3
    for df in (-1, 0, 1):
        for dr in (-1, 0, 1):
            if df == 0 and dr == 0:
                continue
            f, r = f0 + df, r0 + dr
            if not (0 <= f < 8 and 0 <= r < 8):
                continue
            p = board.piece_at(chess.square(f, r))
            if p is None:
                continue
            t = p.symbol().lower()
            h, R = m.piece_mm[t], HEAD_R[t]
            dx, dy = df * PITCH_MM, dr * PITCH_MM
            u, v = dx * ux + dy * uy, -dx * uy + dy * ux
            if h > tip_mm:                               # pad level: a rectangle u in [15.5, PAD_U] (both sides), |v| <= PAD_V
                du = max(abs(u) - PAD_U, 0.0)
                dv = max(abs(v) - PAD_V, 0.0)
                worst = min(worst, math.hypot(du, dv) - R)
            if h > tip_mm + m.screw_mm:                  # screw level
                worst = min(worst, min(math.hypot(u - s * SCREW_U, v) for s in (-1, 1)) - R - SCREW_R)
    return worst


def _norm(rz: float) -> float:
    """The gripper is symmetric over 180 deg: report the equivalent angle in [43, 223)."""
    return 43.0 + ((rz - 43.0) % 180.0)


def best_wrist(board: chess.Board, square: int, piece_type: str, model: GripperModel | None = None,
               step_deg: float = 5.0, min_clear_mm: float = 3.0, tips=None):
    """(rz_deg, tip_mm, clearance_mm): the wrist angle (and fingertip height) with the most room.

    `tips` fixes the allowed fingertip heights (placing: the height the piece was gripped at);
    by default the tested grasp height and two higher ones. Raises GraspBlocked if nothing gets
    `min_clear_mm` of clearance, so the arm refuses instead of guessing."""
    m = model or GripperModel()
    t = piece_type.lower()
    base, top = m.default_grasp[t], m.piece_mm[t] - m.hold_mm
    tips = list(tips) if tips is not None else sorted({base, *(x for x in (top, (base + top) / 2) if x >= base)})
    best = None
    for tip in tips:
        for k in range(int(180 / step_deg)):
            rz = _norm(43.0 + k * step_deg)
            c = _clearance(board, square, tip, rz, m)
            # more clearance first (beyond 6 mm it's all the same), then the lowest tip, then angles already tried on the arm (43, 88, 133), then near 133
            pref = m.preferred_wrist.get(t)
            prefer_ok = bool(pref) and abs(rz - pref[0]) <= pref[1] and c >= 0.0     # preferred angle (flat sides of the knight), if it doesn't touch
            key = (prefer_ok, 0.0 if prefer_ok else min(c, 6.0), -tip, rz in (43.0, 88.0, 133.0), -abs(rz - AXIS_ZERO_DEG))   # then angles already tried on the arm
            if best is None or key > best[0]:
                best = (key, rz, tip, c)
    if best[3] < min_clear_mm and not (t in m.preferred_wrist and best[3] >= 0.0 and
                                       abs(best[1] - m.preferred_wrist[t][0]) <= m.preferred_wrist[t][1]):
        raise GraspBlocked(f"no wrist angle clears the neighbours of {chess.square_name(square)} "
                           f"(best: wrist {best[1]:.0f} deg leaves {best[3]:.1f} mm, need {min_clear_mm:.0f})")
    return best[1], best[2], best[3]
