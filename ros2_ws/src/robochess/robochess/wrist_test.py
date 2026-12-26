"""Smallest possible first motion: rotate joint 6 (the wrist) by +5 deg and back.

  ros2 run robochess wrist_test                 # default +5 deg
  ros2 run robochess wrist_test --ros-args -p delta_deg:=3.0

Needs tm_driver running and the TMflow `team_11_dont_delete` project playing.
Only joint 6 changes; the other joints are commanded to their current angles,
so the gripper just spins in place. Speed is clamped to 5 %.
"""
from __future__ import annotations

import math

import rclpy
from rclpy.node import Node
from tm_msgs.msg import FeedbackState

from .core.arm import Arm
from .tm_arm import TMArm

MAX_DELTA_DEG = 10.0


def current_joints_deg(node: Node, timeout: float = 5.0) -> list[float]:
    got: list[FeedbackState] = []
    sub = node.create_subscription(FeedbackState, "feedback_states", got.append, 10)
    end = node.get_clock().now().nanoseconds + int(timeout * 1e9)
    while not got and node.get_clock().now().nanoseconds < end:
        rclpy.spin_once(node, timeout_sec=0.1)
    node.destroy_subscription(sub)
    if not got:
        raise RuntimeError("no /feedback_states — is tm_driver running?")
    fb = got[-1]
    if fb.robot_error or fb.e_stop:
        raise RuntimeError(f"robot not ready: error={fb.robot_error} e_stop={fb.e_stop}")
    if not fb.project_run:
        raise RuntimeError("TMflow project is not running — press Play on team_11_dont_delete")
    return [math.degrees(j) for j in fb.joint_pos]


def main() -> None:
    rclpy.init()
    node = Node("robochess_wrist_test")
    delta = float(node.declare_parameter("delta_deg", 5.0).value)
    delta = max(-MAX_DELTA_DEG, min(MAX_DELTA_DEG, delta))
    try:
        # geometry is not needed for joint moves; TMArm only uses it for pick/place
        arm = TMArm(geometry=None, node=node, ptp_speed_pct=5)
        start = current_joints_deg(node)
        target = start[:5] + [start[5] + delta]
        fmt = lambda js: ", ".join(f"{j:7.2f}" for j in js)
        print(f"start  : [{fmt(start)}]")
        print(f"target : [{fmt(target)}]   (joint 6 {delta:+.1f} deg, 5 % speed)")
        input("\n>>> ENTER to rotate the wrist, Ctrl-C to abort ")
        arm.move_joints(target)
        print("moved   :", f"[{fmt(current_joints_deg(node))}]")
        input("\n>>> ENTER to rotate back, Ctrl-C to abort ")
        arm.move_joints(start)
        print("back    :", f"[{fmt(current_joints_deg(node))}]")
        print("\nWrist test complete.")
    except KeyboardInterrupt:
        print("\nAborted.")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
