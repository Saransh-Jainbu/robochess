"""First-contact test for the TM5. Run with tm_driver already up.

  ros2 run robochess arm_smoke_test --ros-args -p board:=<path/to/board.yaml>

Steps (each needs ENTER to confirm, Ctrl-C to abort):
  1. gripper open / close
  2. move to HOME (joint space)
  3. hover over a1, h1, a8, h8 at safe_height — check visually that the
     gripper is above the right squares BEFORE ever going lower.
Speeds are clamped low. Keep a hand on the E-stop.
"""
from __future__ import annotations

from pathlib import Path

import rclpy
from rclpy.node import Node

from .core.board_geometry import BoardGeometry
from .tm_arm import TMArm

DEFAULT = Path(__file__).resolve().parent.parent / "config" / "board.yaml"


def confirm(msg: str) -> None:
    input(f"\n>>> {msg}  [ENTER to run, Ctrl-C to abort] ")


def main() -> None:
    rclpy.init()
    node = Node("robochess_arm_smoke_test")
    board_path = node.declare_parameter("board", str(DEFAULT)).value
    geo = BoardGeometry.from_yaml(board_path)
    arm = TMArm(geo, node, ptp_speed_pct=10, line_speed_mm_s=50)
    try:
        confirm("Open gripper")
        arm.gripper(close=False)
        confirm("Close gripper")
        arm.gripper(close=True)
        arm.gripper(close=False)

        confirm(f"Move to HOME joints {arm.home_joints}")
        arm.home()

        for sq in ("a1", "h1", "a8", "h8"):
            p = geo.square_center(sq)
            hover = (p[0], p[1], p[2] + geo.safe_height)
            confirm(f"Hover {geo.safe_height:.0f} mm above {sq} at {tuple(round(v, 1) for v in hover)}")
            arm.move_to(hover, geo.tool_rpy)

        confirm("Return HOME")
        arm.home()
        print("\nSmoke test complete.")
    except KeyboardInterrupt:
        print("\nAborted by user.")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
