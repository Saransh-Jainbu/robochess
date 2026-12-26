#!/usr/bin/env python3
"""Fake TM5 Ethernet Slave: streams $TMSVR binary frames like the real robot (port 5891).

Use it to develop the dashboard's arm panel without the arm:

  python3 scripts/fake_tm_slave.py                 # listens on 127.0.0.1:5891
  make dashboard ROBOT=127.0.0.1                   # dashboard reads it like the real robot

Frame format (binary mode, as seen from our TM5-900 / TMflow 1.88):
  $TMSVR,<len>,<id>,1,<payload>,*<XOR checksum>\\r\\n
  payload = repeated [uint16 nameLen][name][uint16 dataLen][data], little-endian
"""
from __future__ import annotations

import argparse
import math
import socket
import struct
import threading
import time

LAB_POSE = [55.36, -18.49, 106.5, -1.93, 94.18, 10.11]   # recorded 2026-11-30


def item(name: str, data: bytes) -> bytes:
    n = name.encode()
    return struct.pack("<H", len(n)) + n + struct.pack("<H", len(data)) + data


def f32(*vals: float) -> bytes:
    return struct.pack(f"<{len(vals)}f", *vals)


def frame(frame_id: int, t: float) -> bytes:
    joints = [LAB_POSE[k] + 4 * math.sin(t * 0.4 + k) for k in range(6)]
    gripper = int(t / 3) % 2
    x, y, z = 310.1 + 30 * math.sin(t * 0.4), 264.5 + 30 * math.cos(t * 0.4), 343.6
    payload = b"".join([
        item("Robot_Link", b"\x01"), item("Robot_Error", b"\x00"),
        item("Project_Run", b"\x01"), item("Project_Pause", b"\x00"),
        item("Joint_Angle", f32(*joints)),
        item("Coord_Robot_Flange", f32(x + 2.7, y - 10.5, z + 114.5, 177.21, -4.62, 135.48)),
        item("Coord_Robot_Tool", f32(x, y, z, 177.21, -4.62, 135.48)),
        item("ESTOP", b"\x00"), item("Error_Code", struct.pack("<i", 0)),
        *[item(f"End_DO{i}", bytes([gripper if i == 0 else 0])) for i in range(4)],
        *[item(f"End_DI{i}", bytes([1 if i == 0 else 0])) for i in range(3)],
        item("End_AI0", f32(2.23)),
        item("Project_Speed", struct.pack("<i", 5)),
        item("MA_Mode", struct.pack("<i", 2)),
    ])
    data = f"{frame_id},1,".encode() + payload
    body = f"TMSVR,{len(data)},".encode() + data + b","
    cs = 0
    for c in body:
        cs ^= c
    return b"$" + body + f"*{cs:02X}\r\n".encode()


def serve_client(conn: socket.socket, addr, hz: float) -> None:
    print(f"client connected: {addr[0]}:{addr[1]}")
    start, i = time.time(), 0
    try:
        while True:
            conn.sendall(frame(i % 1000, time.time() - start))
            i += 1
            time.sleep(1 / hz)
    except OSError:
        print(f"client left: {addr[0]}:{addr[1]}")
    finally:
        conn.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5891)
    ap.add_argument("--hz", type=float, default=20.0)
    args = ap.parse_args()
    srv = socket.create_server((args.host, args.port), reuse_port=False)
    print(f"Fake TM Ethernet Slave on {args.host}:{args.port} at {args.hz:g} Hz (Ctrl-C to stop)")
    while True:
        conn, addr = srv.accept()
        threading.Thread(target=serve_client, args=(conn, addr, args.hz), daemon=True).start()


if __name__ == "__main__":
    main()
