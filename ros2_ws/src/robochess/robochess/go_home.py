"""Park the arm in Techman's standard home pose (0, 0, 90, 0, 90, 0 degrees).

  ros2 run robochess go_home                          # ~10 % effective speed
  ros2 run robochess go_home --ros-args -p speed_pct:=20.0

First rises straight up to at least `clear_mm` above the board (away from the
pieces), then turns the joints to the home pose. Needs tm_driver running and
the TMflow Listen project playing.
"""
from __future__ import annotations

from pathlib import Path

import rclpy
from rclpy.node import Node

from .core.board_geometry import BoardGeometry
from .hover_test import project_speed, tool_now
from .tm_arm import TMArm
from .wrist_test import current_joints_deg

HOME = (0.0, 0.0, 90.0, 0.0, 90.0, 0.0)
DEFAULT = Path(__file__).resolve().parent.parent / "config" / "board.yaml"


def main() -> None:
    rclpy.init()
    node = Node("robochess_go_home")
    speed = max(1.0, min(50.0, float(node.declare_parameter("speed_pct", 10.0).value)))
    clear = float(node.declare_parameter("clear_mm", 250.0).value)
    geo = BoardGeometry.from_yaml(DEFAULT)
    try:
        start = current_joints_deg(node)
        ps = project_speed(node)
        eff = min(speed, ps)
        arm = TMArm(geo, node, ptp_speed_pct=max(1, min(100, round(eff * 100 / ps))),
                    line_speed_mm_s=max(5, min(1000, round(eff / 100 * 250 * 100 / ps))))
        print(f"slider {ps} % -> ~{eff:.0f} % effective")
        print("start joints:", [round(j, 1) for j in start])
        tip = tool_now(node)
        board_z = geo.a1[2]
        if tip[2] - board_z < clear:
            up = (tip[0], tip[1], board_z + clear)
            print(f"-> rising straight up to {clear:.0f} mm above the board", flush=True)
            arm.move_to(up, geo.tool_rpy, linear=True)
        print(f"-> joints to home {HOME}", flush=True)
        arm.move_joints(HOME)
        print("at home:", [round(j, 1) for j in current_joints_deg(node)])
    except KeyboardInterrupt:
        print("\nAborted.")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
