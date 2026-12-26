"""Step-by-step pick-and-place tests, one stage per run.

  ros2 run robochess pick_test --ros-args -p stage:=hover -p square:=e2 -p height_mm:=70.0
  ros2 run robochess pick_test --ros-args -p stage:=pick_return -p square:=e2 -p grasp_mm:=15.0
  ros2 run robochess pick_test --ros-args -p stage:=move -p square:=e2 -p to:=e4 -p grasp_mm:=15.0

Stages
  hover        open gripper, go over `square` at safe height, then slowly down to
               `height_mm` above the board and stay there (nothing is touched)
  pick_return  pick the piece on `square` at `grasp_mm`, lift 50 mm, put it back
  move         pick from `square`, place on `to`

Heights are fingertip heights above the board surface (from config/board.yaml).
Travel uses `speed_pct` (effective, default 10 %); every vertical move near the
pieces uses `descend_mm_s` (effective, default 10 mm/s). Never goes below 5 mm.
"""
from __future__ import annotations

import time
from pathlib import Path

import rclpy
from rclpy.node import Node

from .core.board_geometry import BoardGeometry
from .hover_test import project_speed, tool_now
from .tm_arm import TMArm
from .wrist_test import current_joints_deg

TALLEST_MM = 49.0      # king 49 mm (queen 44, pawn 25); a held piece hangs `grasp height` below the fingertips
CLEARANCE_MM = 25.0
DEFAULT = Path(__file__).resolve().parent.parent / "config" / "board.yaml"
MIN_MM = 5.0


def main() -> None:
    rclpy.init()
    node = Node("robochess_pick_test")
    P = lambda name, default: node.declare_parameter(name, default).value
    stage = str(P("stage", "hover"))
    square, to = str(P("square", "e2")), str(P("to", "e4"))
    height = max(MIN_MM, float(P("height_mm", 70.0)))
    grasp = max(MIN_MM, float(P("grasp_mm", 15.0)))
    lift = float(P("lift_mm", 50.0))
    speed = max(1.0, min(100.0, float(P("speed_pct", 10.0))))
    descend = max(2.0, min(100.0, float(P("descend_mm_s", 10.0))))
    geo = BoardGeometry.from_yaml(str(P("board", str(DEFAULT))))
    safe = geo.safe_height
    try:
        current_joints_deg(node)                         # refuses on error / e-stop / project stopped
        ps = project_speed(node)
        eff = min(speed, ps)
        travel = TMArm(geo, node, ptp_speed_pct=max(1, min(100, round(eff * 100 / ps))),
                       line_speed_mm_s=max(5, min(1000, round(eff / 100 * 250 * 100 / ps))))
        slow_cmd = max(2, min(1000, round(descend * 100 / ps)))
        print(f"slider {ps} % -> travel ~{eff:.0f} %, near the pieces ~{descend:.0f} mm/s")
        rz = float(P("rz_deg", geo.tool_rpy[2]))          # wrist angle; +-90 swaps which axis the fingers/screws lie on
        rpy = (geo.tool_rpy[0], geo.tool_rpy[1], rz)

        def at(sq, h):
            c = geo.location(sq)            # squares, "graveyard" or "reserve"
            return (c[0], c[1], c[2] + h)

        def slow_line(target):
            fast = travel.line_speed
            travel.line_speed = slow_cmd
            try:
                travel.move_to(target, rpy, linear=True)
            finally:
                travel.line_speed = fast

        def report(label, target):
            got = tool_now(node)
            err = sum((a - b) ** 2 for a, b in zip(got[:2], target[:2])) ** 0.5
            print(f"   {label}: fingertip {tuple(round(v, 1) for v in got)}  (xy error {err:.1f} mm)", flush=True)

        def pick(sq, h):
            print(f"-> over {sq} at safe height, gripper open", flush=True)
            travel.gripper(close=False)
            travel.move_to(at(sq, safe), rpy, linear=True)
            print(f"-> slowly down to {h:.0f} mm", flush=True)
            slow_line(at(sq, h)); report("at grasp height", at(sq, h))
            travel.gripper(close=True); time.sleep(0.6)
            print(f"-> closed, lifting {lift:.0f} mm", flush=True)
            slow_line(at(sq, h + lift))
            # go straight up to travel height BEFORE any sideways move, so the held piece
            # never sweeps through taller neighbours (queen/king are the tallest pieces)
            travel.move_to(at(sq, max(safe, TALLEST_MM + h + CLEARANCE_MM)), rpy, linear=True)

        def place(sq, h):
            travel.move_to(at(sq, max(safe, TALLEST_MM + h + CLEARANCE_MM)), rpy, linear=True)
            print(f"-> slowly down onto {sq}", flush=True)
            slow_line(at(sq, h + 2.0)); report("at place height", at(sq, h))
            travel.gripper(close=False); time.sleep(0.6)
            print("-> released, rising", flush=True)
            slow_line(at(sq, h + lift))
            travel.move_to(at(sq, safe), rpy, linear=True)

        if stage == "hover":
            print(f"-> gripper open, over {square} at safe height ({safe:.0f} mm)", flush=True)
            travel.gripper(close=False)
            travel.move_to(at(square, safe), rpy, linear=True)
            print(f"-> slowly down to {height:.0f} mm above the board", flush=True)
            slow_line(at(square, height))
            report(f"holding over {square}", at(square, height))
            print("Stage 1 done: the arm stays here. Check the piece is centred between the fingers.")
        elif stage == "pick_return":
            pick(square, grasp)
            print("   holding the piece 2 s", flush=True); time.sleep(2)
            slow_line(at(square, grasp + 2.0)); report("put back", at(square, grasp))
            travel.gripper(close=False); time.sleep(0.6)
            slow_line(at(square, grasp + lift)); travel.move_to(at(square, safe), rpy, linear=True)
            print("Stage 2 done.")
        elif stage == "move":
            pick(square, grasp)
            place(to, grasp)
            print(f"Stage 3 done: {square} -> {to}.")
        else:
            print(f"unknown stage {stage!r}: use hover, pick_return or move")
    except KeyboardInterrupt:
        print("\nAborted.")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
