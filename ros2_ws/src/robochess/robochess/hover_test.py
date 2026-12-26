"""Hover test: fly the closed fingertips over the four corner squares, staying high.

  ros2 run robochess hover_test                      # 120 mm above the board, 10 % speed
  ros2 run robochess hover_test --ros-args -p height_mm:=100.0 -p pause_s:=3.0

Path: PTP to a point well above a1, straight Line down to hover height, then straight
Lines a1 -> h1 -> h8 -> a8 -> a1 at constant height (so nothing can dip toward the
pieces between corners), then Line back up. Never goes below `height_mm` above the
board surface. Needs tm_driver running and the TMflow Listen project playing.
"""
from __future__ import annotations

import time

import rclpy
from rclpy.node import Node
from tm_msgs.msg import FeedbackState

from .core.board_geometry import BoardGeometry
from .tm_arm import TMArm
from .wrist_test import current_joints_deg

DEFAULT = __import__("pathlib").Path(__file__).resolve().parent.parent / "config" / "board.yaml"
MIN_HEIGHT = 60.0


def project_speed(node: Node) -> int:
    got: list[FeedbackState] = []
    sub = node.create_subscription(FeedbackState, "feedback_states", got.append, 10)
    while not got:
        rclpy.spin_once(node, timeout_sec=0.1)
    node.destroy_subscription(sub)
    return max(1, int(got[-1].project_speed) or 100)


def tool_now(node: Node) -> list[float]:
    got: list[FeedbackState] = []
    sub = node.create_subscription(FeedbackState, "feedback_states", got.append, 10)
    while not got:
        rclpy.spin_once(node, timeout_sec=0.1)
    node.destroy_subscription(sub)
    p = got[-1].tool_pose
    return [p[0] * 1000, p[1] * 1000, p[2] * 1000]


def main() -> None:
    rclpy.init()
    node = Node("robochess_hover_test")
    board = node.declare_parameter("board", str(DEFAULT)).value
    height = max(MIN_HEIGHT, float(node.declare_parameter("height_mm", 120.0).value))
    pause = float(node.declare_parameter("pause_s", 3.0).value)
    target = max(1.0, min(100.0, float(node.declare_parameter("speed_pct", 5.0).value)))
    geo = BoardGeometry.from_yaml(board)
    try:
        current_joints_deg(node)                       # refuses if error / e-stop / project not running
        # TMflow multiplies our speeds by its project speed (5 % in Manual mode by default).
        # Scale commands so the *actual* speed is gentle whatever the slider says.
        # speed_pct = the speed we actually want (capped at 50 %); the slider caps what's reachable.
        ps = project_speed(node)
        eff = min(target, ps)
        if eff < target:
            print(f"!! TMflow project speed is {ps} %: can only reach {eff:.0f} % (raise it on the robot stick for {target:.0f} %)")
        ptp = max(1, min(100, round(eff * 100 / ps)))
        line_eff = eff / 100 * 250                              # 250 mm/s = TM manual-mode limit
        line = max(5, min(1000, round(line_eff * 100 / ps)))
        print(f"Project speed {ps} % -> command PTP {ptp} %, Line {line} mm/s "
              f"(effective ~{eff:.0f} % joint speed, ~{line_eff:.0f} mm/s straight)")
        arm = TMArm(geo, node, ptp_speed_pct=ptp, line_speed_mm_s=line)
        rpy = geo.tool_rpy
        above = lambda sq, h: tuple(c + (h if i == 2 else 0) for i, c in enumerate(geo.square_center(sq)))
        print(f"Hover height {height:.0f} mm above the board (z = {geo.a1[2] + height:.1f}), tool rpy {rpy}")

        approach = above("a1", height + 80)
        print(f"PTP  -> above a1 at +{height + 80:.0f} mm  {tuple(round(v, 1) for v in approach)}")
        arm.move_to(approach, rpy)
        for sq in ("a1", "h1", "h8", "a8", "a1"):
            target = above(sq, height)
            print(f"LINE -> hover over {sq}  {tuple(round(v, 1) for v in target)}", flush=True)
            start, t0 = tool_now(node), time.monotonic()
            arm.move_to(target, rpy, linear=True)
            dist = sum((a - b) ** 2 for a, b in zip(start, target)) ** 0.5
            dt = time.monotonic() - t0
            if dist > 20:
                print(f"       {dist:.0f} mm in {dt:.1f} s = {dist / dt:.1f} mm/s actual", flush=True)
            got = tool_now(node)
            err = ((got[0] - target[0]) ** 2 + (got[1] - target[1]) ** 2) ** 0.5
            print(f"       arrived: fingertip {tuple(round(v, 1) for v in got)}  (xy error {err:.1f} mm)", flush=True)
            time.sleep(pause)
        print(f"LINE -> back up to +{height + 80:.0f} mm")
        arm.move_to(approach, rpy, linear=True)
        print("Hover test complete.")
    except KeyboardInterrupt:
        print("\nAborted.")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
