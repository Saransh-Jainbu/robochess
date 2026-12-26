"""Print the current fingertip position once (non-interactive helper for calibration).

  ros2 run robochess read_tip            # uses robot.tcp from config/board.yaml
  ros2 run robochess read_tip -- a1      # also stores it in captures/calib_points.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import rclpy
import yaml
from rclpy.node import Node

from .calibrate_board import SRC_CONFIG, read_fingertip

POINTS_FILE = Path(__file__).resolve().parents[4] / "captures" / "calib_points.json"


def main() -> None:
    name = next((a for a in sys.argv[1:] if not a.startswith("-")), None)
    rclpy.init()
    node = Node("robochess_read_tip")
    try:
        tcp = yaml.safe_load(SRC_CONFIG.read_text())["robot"]["tcp"]
        p = read_fingertip(node, tcp, samples=20)
        print(f"fingertip: x={p[0]:.1f}  y={p[1]:.1f}  z={p[2]:.1f} mm")
        if name:
            POINTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            pts = json.loads(POINTS_FILE.read_text()) if POINTS_FILE.exists() else {}
            pts[name] = [round(float(v), 2) for v in p]
            POINTS_FILE.write_text(json.dumps(pts, indent=2))
            print(f"stored as {name} in {POINTS_FILE}")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
