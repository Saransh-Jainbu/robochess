"""Board calibration: hand-guide the fingertips to a1, h1, a8 and record them.

  ros2 run robochess calibrate_board
  ros2 run robochess calibrate_board --ros-args -p square_mm:=50.0

Only tm_driver needs to run (Ethernet Slave). The TMflow project may be stopped,
so hand-guiding is allowed: fingertip positions are computed from the flange pose
plus the TCP offset ourselves, rather than trusting the robot's tool pose.
Writes the three points into config/board.yaml (other lines/comments untouched).
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import rclpy
import yaml
from rclpy.node import Node
from tm_msgs.msg import FeedbackState

SRC_CONFIG = Path(__file__).resolve().parent.parent / "config" / "board.yaml"


def rot(rx: float, ry: float, rz: float) -> np.ndarray:
    """TM pose convention: R = Rz @ Ry @ Rx (angles in radians). Verified on the arm."""
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return Rz @ Ry @ Rx


def fingertip_mm(flange_pose_m_rad, tcp_mm) -> np.ndarray:
    p = np.array(flange_pose_m_rad[:3]) * 1000.0
    return p + rot(*flange_pose_m_rad[3:6]) @ np.array(tcp_mm[:3])


def read_fingertip(node: Node, tcp_mm, samples: int = 10) -> np.ndarray:
    got: list[FeedbackState] = []
    sub = node.create_subscription(FeedbackState, "feedback_states", got.append, 50)
    end = node.get_clock().now().nanoseconds + int(5e9)
    while len(got) < samples and node.get_clock().now().nanoseconds < end:
        rclpy.spin_once(node, timeout_sec=0.05)
    node.destroy_subscription(sub)
    if not got:
        raise RuntimeError("no /feedback_states — is tm_driver running?")
    pts = np.array([fingertip_mm(list(m.tool0_pose), tcp_mm) for m in got])
    if np.ptp(pts, axis=0).max() > 0.5:
        print("   ! arm was moving while reading — hold still and retry")
    return pts.mean(axis=0)


def write_points(path: Path, points: dict[str, np.ndarray]) -> None:
    text = path.read_text()
    for name, p in points.items():
        vals = f"[{p[0]:.1f}, {p[1]:.1f}, {p[2]:.1f}]"
        text, n = re.subn(rf"(?m)^(\s*{name}:\s*)\[[^\]]*\]", rf"\g<1>{vals}", text, count=1)
        if n != 1:
            raise RuntimeError(f"could not find '{name}:' in {path}")
    path.write_text(text)


def main() -> None:
    rclpy.init()
    node = Node("robochess_calibrate_board")
    cfg_path = Path(node.declare_parameter("board", str(SRC_CONFIG)).value)
    square_mm = float(node.declare_parameter("square_mm", 0.0).value)
    cfg = yaml.safe_load(cfg_path.read_text())
    tcp = cfg["robot"]["tcp"]
    print(f"Config: {cfg_path}\nTCP offset: {tcp[:3]} mm\n")
    print("For each square: hand-guide the arm so the CLOSED fingertips sit in the")
    print("CENTRE of the square, about 1-2 mm above the board surface. Then press ENTER.\n")

    points: dict[str, np.ndarray] = {}
    try:
        for sq in ("a1", "h1", "a8"):
            while True:
                input(f">>> fingertips on centre of {sq.upper()}, then ENTER ")
                p = read_fingertip(node, tcp)
                print(f"    {sq}: x={p[0]:.1f}  y={p[1]:.1f}  z={p[2]:.1f} mm")
                if input("    keep? [Y/n] ").strip().lower() in ("", "y", "yes"):
                    points[sq] = p
                    break

        a1, h1, a8 = points["a1"], points["h1"], points["a8"]
        file_len, rank_len = np.linalg.norm(h1 - a1), np.linalg.norm(a8 - a1)
        angle = math.degrees(math.acos(np.dot(h1 - a1, a8 - a1) / (file_len * rank_len)))
        tilt = abs(max(a1[2], h1[2], a8[2]) - min(a1[2], h1[2], a8[2]))
        print("\nCheck:")
        print(f"  a1→h1 = {file_len:.1f} mm  → square = {file_len / 7:.1f} mm")
        print(f"  a1→a8 = {rank_len:.1f} mm  → square = {rank_len / 7:.1f} mm")
        print(f"  angle between edges = {angle:.1f}°   (should be ~90)")
        print(f"  height difference   = {tilt:.1f} mm  (should be < 3)")
        warn = []
        if abs(file_len - rank_len) > 7:
            warn.append("edges differ by >1 mm per square")
        if abs(angle - 90) > 2:
            warn.append("edges not square — wrong corner touched?")
        if square_mm and abs(file_len / 7 - square_mm) > 1.5:
            warn.append(f"square size differs from measured {square_mm} mm")
        if tilt > 3:
            warn.append("board not level")
        for w in warn:
            print("  ! " + w)

        if input("\nSave to board.yaml? [y/N] ").strip().lower() in ("y", "yes"):
            write_points(cfg_path, points)
            print(f"Saved a1/h1/a8 to {cfg_path}")
        else:
            print("Not saved.")
    except KeyboardInterrupt:
        print("\nAborted, nothing saved.")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
