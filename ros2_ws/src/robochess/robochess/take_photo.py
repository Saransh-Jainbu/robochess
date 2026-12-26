"""Go to the photo pose, take a fresh wrist-camera photo and read the board.

  ros2 run robochess take_photo                                   # photo + who stands where
  ros2 run robochess take_photo --ros-args -p fen:="<FEN>"        # also compare with the game
  ros2 run robochess take_photo --ros-args -p save_pose:=true     # remember the CURRENT pose as photo pose

How it works: the TMflow project loops Listen1 -> Vision -> Listen1. `ScriptExit()` leaves Listen1,
the Vision node photographs from the current arm pose and posts it to the camera receiver
(captures/latest.jpg), then the project is back on Listen1 and accepts motion again.
Needs: tm_driver, `make camera` (receiver) and the TMflow project running.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import chess
import cv2
import rclpy
from rclpy.node import Node

from .core.board_geometry import BoardGeometry
from .hover_test import project_speed, tool_now
from .tm_arm import TMArm
from .vision.occupancy import read_board, render
from .wrist_test import current_joints_deg

PKG = Path(__file__).resolve().parent.parent
BOARD = PKG / "config" / "board.yaml"
POSE = PKG / "config" / "photo_pose.json"
LATEST = PKG.parents[2] / "captures" / "latest.jpg"
CLEAR_MM = 250.0


def fen_occupancy(fen: str) -> dict[str, str]:
    b = chess.Board(fen)
    return {chess.square_name(s): "W" if p.color else "B" for s, p in b.piece_map().items()}


def photo(arm: TMArm, node: Node, timeout: float = 20.0) -> Path:
    """Leave Listen1 so the Vision node shoots, wait for the new image and for Listen1 again."""
    t0 = LATEST.stat().st_mtime if LATEST.exists() else 0.0
    arm._send("ScriptExit()")
    end = time.time() + timeout
    while not (LATEST.exists() and LATEST.stat().st_mtime > t0):
        rclpy.spin_once(node, timeout_sec=0.1)
        if time.time() > end:
            raise TimeoutError("no new photo arrived: is `make camera` running and is the Listen1 -> Vision arrow in TMflow?")
    time.sleep(0.15)                                     # let the file finish writing
    while True:                                          # back on Listen1 once a script is accepted
        try:
            arm.set_tcp(arm.tcp)                         # TCP applies per project run: re-send it
            return LATEST
        except RuntimeError:
            pass
        rclpy.spin_once(node, timeout_sec=0.3)
        if time.time() > end:
            raise TimeoutError("project did not come back to Listen1")


def go_to_photo_pose(arm: TMArm, node: Node, geo: BoardGeometry) -> None:
    """Straight up out of the pieces if needed, then joint move to the saved photo pose."""
    target = json.loads(POSE.read_text())["joints_deg"]
    joints = current_joints_deg(node)
    if max(abs(a - b) for a, b in zip(joints, target)) > 1.0:
        tip = tool_now(node)
        if tip[2] - geo.a1[2] < CLEAR_MM:
            arm.move_to((tip[0], tip[1], geo.a1[2] + CLEAR_MM), geo.tool_rpy, linear=True)
        arm.move_joints(target)


def main() -> None:
    rclpy.init()
    node = Node("robochess_take_photo")
    save = bool(node.declare_parameter("save_pose", False).value)
    fen = str(node.declare_parameter("fen", "").value)
    speed = max(1.0, min(50.0, float(node.declare_parameter("speed_pct", 20.0).value)))
    geo = BoardGeometry.from_yaml(BOARD)
    try:
        joints = current_joints_deg(node)
        if save:
            POSE.write_text(json.dumps({"joints_deg": [round(j, 3) for j in joints]}, indent=2))
            print(f"photo pose saved: {[round(j, 1) for j in joints]}")
            return
        ps = project_speed(node)
        eff = min(speed, ps)
        arm = TMArm(geo, node, ptp_speed_pct=max(1, min(100, round(eff * 100 / ps))),
                    line_speed_mm_s=max(5, min(1000, round(eff / 100 * 250 * 100 / ps))))
        print("-> to the photo pose", flush=True)
        go_to_photo_pose(arm, node, geo)
        print("-> photo", flush=True)
        path = photo(arm, node)
        occ = read_board(cv2.imread(str(path)))
        print(render(occ))
        if fen:
            want = fen_occupancy(fen)
            diff = {s: (want.get(s, "."), occ.get(s, ".")) for s in set(want) | set(occ) if want.get(s) != occ.get(s)}
            print("matches the game" if not diff else
                  "differences (game -> camera): " + ", ".join(f"{s} {a}->{b}" for s, (a, b) in sorted(diff.items())))
    except KeyboardInterrupt:
        print("\nAborted.")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
