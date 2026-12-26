"""Real TM5 backend via the official Techman ROS 2 driver (tmr_ros2, humble branch).

Prerequisites on the robot (TMflow):
  1. A project containing a *Listen* node, running (the driver's script channel, port 5890).
  2. System > Setting > Connection > Ethernet Slave: enabled (status channel, port 5891).
Then on the PC:  ros2 run tm_driver tm_driver robot_ip:=<ROBOT_IP>

We send TMscript through /send_script and block on QueueTag acknowledgements so
each pick/place finishes before the next starts.

NOTE: verify on hardware — written against tmr_ros2 humble; field names of
StaResponse / SetIO may need adjusting to the driver version you build.
"""
from __future__ import annotations

import threading
import time

import rclpy
from rclpy.node import Node
from tm_msgs.msg import StaResponse
from tm_msgs.srv import SendScript, SetIO

from .core.arm import Arm
from .core.board_geometry import BoardGeometry


class TMArm(Arm):
    def __init__(self, geometry: BoardGeometry, node: Node,
                 ptp_speed_pct: int = 20, line_speed_mm_s: int = 100,
                 gripper_pin: int = 0, home_joints=(0, 0, 90, 0, 90, 0),
                 tcp=(0.0, 0.0, 115.0, 0.0, 0.0, 0.0)):
        super().__init__(geometry)
        self.node = node
        self.ptp_speed = ptp_speed_pct          # keep LOW until calibration is trusted
        self.line_speed = line_speed_mm_s
        self.gripper_pin = gripper_pin          # End Module DO0: ON = close, OFF = open
        self.home_joints = home_joints
        self._tag = 0
        self._done = threading.Event()
        self._waiting_tag = None

        self.script_cli = node.create_client(SendScript, "send_script")
        self.io_cli = node.create_client(SetIO, "set_io")
        node.create_subscription(StaResponse, "sta_response", self._on_sta, 10)
        for cli in (self.script_cli, self.io_cli):
            if not cli.wait_for_service(timeout_sec=5.0):
                raise RuntimeError(f"{cli.srv_name} not available — is tm_driver running?")
        self.set_tcp(tcp)

    # ---- low level ----
    def _send(self, script: str, check: bool = True) -> None:
        req = SendScript.Request(id="robochess", script=script)
        fut = self.script_cli.call_async(req)
        rclpy.spin_until_future_complete(self.node, fut, timeout_sec=5.0)
        if check and (not fut.result() or not fut.result().ok):
            raise RuntimeError(f"send_script failed: {script}")

    def set_tcp(self, tcp) -> None:
        """Make all poses refer to the gripper fingertips (mm / deg, flange frame).

        Applies only while the TMflow project runs, so it is re-sent on every connect.
        The driver reports ok=False for ChangeTCP even though the robot applies it
        (verified 2026-11-30: tool Z moved 115 mm from flange), so don't check.
        """
        self.tcp = tuple(float(v) for v in tcp)
        self._send("ChangeTCP(" + ",".join(f"{v:.2f}" for v in self.tcp) + ")", check=False)

    def _on_sta(self, msg: StaResponse) -> None:
        # QueueTag replies: subcmd '01', data like '01,true' (tag is zero-padded)
        if msg.subcmd == "01" and self._waiting_tag is not None:
            tag, _, state = msg.subdata.partition(",")
            try:
                tag_num = int(tag.strip())
            except ValueError:
                return
            if tag_num == self._waiting_tag and state.strip().lower() == "true":
                self._done.set()

    def _wait_motion(self, timeout: float = 120.0) -> None:
        self._tag = self._tag % 15 + 1           # TM supports tags 1..15
        self._waiting_tag = self._tag
        self._done.clear()
        self._send(f"QueueTag({self._tag},1)")
        end = self.node.get_clock().now().nanoseconds + int(timeout * 1e9)
        while not self._done.is_set():
            rclpy.spin_once(self.node, timeout_sec=0.05)
            if self.node.get_clock().now().nanoseconds > end:
                raise TimeoutError("arm motion did not finish")

    # ---- Arm interface ----
    def move_to(self, xyz, rpy, linear=False):
        x, y, z = xyz
        rx, ry, rz = rpy
        if linear:
            cmd = f'Line("CAP",{x:.2f},{y:.2f},{z:.2f},{rx:.2f},{ry:.2f},{rz:.2f},{self.line_speed},200,0,false)'
        else:
            cmd = f'PTP("CPP",{x:.2f},{y:.2f},{z:.2f},{rx:.2f},{ry:.2f},{rz:.2f},{self.ptp_speed},200,0,false)'
        self._send(cmd)
        self._wait_motion()

    def gripper(self, close):
        req = SetIO.Request(module=SetIO.Request.MODULE_ENDEFFECTOR,
                            type=SetIO.Request.TYPE_DIGITAL_OUT,
                            pin=self.gripper_pin,
                            state=float(SetIO.Request.STATE_ON if close else SetIO.Request.STATE_OFF))
        fut = self.io_cli.call_async(req)
        rclpy.spin_until_future_complete(self.node, fut, timeout_sec=5.0)
        if not fut.result() or not fut.result().ok:
            raise RuntimeError(f"gripper {'close' if close else 'open'} command failed")
        time.sleep(0.6)                          # gripper actuation time; tune per gripper

    def move_joints(self, joints_deg) -> None:
        """Joint-space PTP to 6 absolute joint angles (degrees)."""
        if len(joints_deg) != 6:
            raise ValueError("need 6 joint angles")
        j = ",".join(f"{v:.2f}" for v in joints_deg)
        self._send(f'PTP("JPP",{j},{self.ptp_speed},200,0,false)')
        self._wait_motion()

    def home(self):
        self.move_joints(self.home_joints)
