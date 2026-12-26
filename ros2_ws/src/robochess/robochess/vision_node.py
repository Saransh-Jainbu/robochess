"""Live vision: watch the board through a fixed camera and play the human's moves automatically.

  python3 -m robochess.vision_node --camera sim        # simulated camera + virtual hand/arm
  python3 -m robochess.vision_node --camera 0          # USB webcam / Gemini 2 colour stream (/dev/video0)
  python3 -m robochess.vision_node --camera /dev/video2
  python3 -m robochess.vision_node --camera tm         # TM wrist camera snapshots (captures/latest.jpg)

How a move is detected (no "done" button):
  hand/arm moves over the board  -> motion
  board still for ~1 s           -> compare with the last still board, square by square
  changed squares == a legal move -> POST /api/move {"source": "camera"} to the game server
After the robot moves, the camera checks that the board now matches the game (error recovery).

HTTP API (port 8770, proxied by the dashboard under /vision/):
  GET  /frame.jpg                -> latest camera frame with overlay
  GET  /status                   -> JSON state for the dashboard
  POST /calibrate {"corners": [[x,y] x4]}  outer corners a1, h1, h8, a8 in frame pixels
  POST /resync                   -> trust the current board as matching the game
  POST /sim {"autoplay": bool}   -> simulated camera only: let the virtual human play White
"""
from __future__ import annotations

import argparse
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import chess
import cv2
import numpy as np
import yaml

from .core.move_detection import DetectionStatus, expected_changes, match_move_from_changes
from .vision.board_vision import BoardWarp, MotionGate, change_scores

CONFIG = Path(__file__).resolve().parent.parent / "config" / "vision.yaml"
CAPTURES = Path(__file__).resolve().parents[4] / "captures"
CHANGE_T = 0.18


def pos_key(fen: str) -> str:
    b = chess.Board(fen)
    return f"{b.board_fen()} {'w' if b.turn else 'b'}"


# ---------------------------------------------------------------------- camera sources
class OpenCVCamera:
    def __init__(self, src):
        self.name = f"camera {src}"
        self.cap = cv2.VideoCapture(src, cv2.CAP_V4L2) if isinstance(src, int) else cv2.VideoCapture(src)
        if isinstance(src, int):
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        if not self.cap.isOpened():
            raise RuntimeError(f"cannot open camera {src}")

    def read(self):
        ok, frame = self.cap.read()
        return frame if ok else None


class TMSnapshotCamera:
    """Uses the newest wrist-camera frame pushed by tm_camera_server (slow, but no extra camera)."""

    def __init__(self, folder: Path = CAPTURES):
        self.name, self.folder, self._mtime, self._frame = "TM wrist camera (snapshots)", folder, 0.0, None

    def read(self):
        p = self.folder / "latest.jpg"
        if p.exists() and p.stat().st_mtime != self._mtime:
            self._mtime = p.stat().st_mtime
            self._frame = cv2.imread(str(p))
        time.sleep(0.05)
        return self._frame


class SimCamera:
    def __init__(self, game_url: str):
        from .vision.sim_camera import SimWorld
        self.world = SimWorld(game_url).start()
        self.name = "simulated camera"

    def read(self):
        time.sleep(0.02)
        return self.world.render()


# ---------------------------------------------------------------------- vision node
class VisionNode:
    def __init__(self, camera, game_url: str, fps: float = 12.0, settle_s: float = 1.0):
        self.cam = camera
        self.game_url = game_url
        self.fps = fps
        self.lock = threading.Lock()
        self.gate = MotionGate(settle_s=settle_s)
        self.warp: BoardWarp | None = None
        self.ref = None                  # warped still frame that matches self.ref_key
        self.ref_key = None              # position key (board + side to move) the reference shows
        self.ref_fen = None
        self.game = None                 # latest /api/state from the game server
        self.scores = np.zeros(64, np.float32)
        self.state = "starting"          # starting|calibrate|watching|motion|thinking|robot|mismatch|uncertain|offline
        self.message = "Starting camera…"
        self.last = None                 # last detection {"uci","san","t"}
        self.candidate = None            # (uci, first_seen) — must persist before we act
        self.jpeg = None
        self.frame_size = (0, 0)
        self.real_fps = 0.0
        self._load_calibration()

    # ---- calibration
    def _load_calibration(self):
        if isinstance(self.cam, SimCamera):
            self.warp = BoardWarp(self.cam.world.corners)
            return
        try:
            cfg = yaml.safe_load(CONFIG.read_text()) or {}
            corners = (cfg.get("cameras") or {}).get(self.cam.name)
            if corners:
                self.warp = BoardWarp(corners)
        except (OSError, yaml.YAMLError, ValueError):
            pass

    def calibrate(self, corners) -> None:
        warp = BoardWarp(corners)
        with self.lock:
            self.warp, self.ref, self.ref_key = warp, None, None
        if not isinstance(self.cam, SimCamera):
            cfg = {}
            if CONFIG.exists():
                cfg = yaml.safe_load(CONFIG.read_text()) or {}
            cfg.setdefault("cameras", {})[self.cam.name] = [[round(float(x), 1), round(float(y), 1)] for x, y in corners]
            CONFIG.write_text("# Board corners (a1, h1, h8, a8 outer corners) per camera, set from the app\n"
                              + yaml.safe_dump(cfg, sort_keys=False))

    def resync(self):
        with self.lock:
            self.ref, self.ref_key = None, None   # next still frame becomes the reference

    # ---- game server
    def _poll_game(self):
        while True:
            try:
                with urllib.request.urlopen(self.game_url + "/api/state", timeout=2) as r:
                    self.game = json.load(r)
            except (OSError, ValueError):
                self.game = None
            time.sleep(0.25)

    def _post_move(self, uci: str) -> tuple[bool, str]:
        req = urllib.request.Request(self.game_url + "/api/move",
                                     data=json.dumps({"text": uci, "source": "camera"}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return True, json.load(r).get("message", "")
        except urllib.error.HTTPError as e:
            return False, json.load(e).get("message", "rejected")
        except OSError as e:
            return False, str(e)

    def _set(self, state, message):
        self.state, self.message = state, message

    # ---- main loop
    def step(self, frame):
        g = self.game
        if self.warp is None:
            self._set("calibrate", "Click the 4 board corners in the Camera tab: a1, h1, h8, a8")
            return
        warped = self.warp.warp(frame)
        still = self.gate.update(warped)
        if g is None:
            self._set("offline", "Waiting for the game server")
            return
        if not still:
            self.candidate = None
            if self.state not in ("mismatch",):
                self._set("motion", "Hand over the board — waiting for it to leave")
            return
        key = pos_key(g["fen"])
        if self.ref is None:
            self.ref, self.ref_key, self.ref_fen = warped, key, g["fen"]
            self._set("watching", "Board captured — make your move on the board")
            return
        if g["phase"] in ("robot_thinking", "robot_moving"):
            self._set("robot", "Robot's turn — watching the arm")
            return
        self.scores = change_scores(self.ref, warped)

        if self.ref_key != key:
            # The game moved on without us (robot move, a move typed in the app, takeback, new game):
            # check that the physical board now shows the game's position.
            exp = expected_changes(self.ref_fen, g["fen"])
            seen = {sq for sq in chess.SQUARES if self.scores[sq] > CHANGE_T}
            extra = seen - exp
            if exp and all(self.scores[sq] > CHANGE_T * 0.7 for sq in exp) and not extra:
                self.ref, self.ref_key, self.ref_fen = warped, key, g["fen"]
                last = g["uci_moves"][-1] if g["uci_moves"] else ""
                self._set("watching", f"Board matches the game{f' (after {last})' if last else ''} — your move")
            elif not seen:
                names = ", ".join(sorted(chess.square_name(s) for s in exp))
                robots_move = chess.Board(self.ref_fen).turn == chess.BLACK
                if robots_move:
                    self._set("robot", f"Waiting for the arm to place the piece ({names})")
                else:
                    self._set("mismatch", f"Play that move on the board too ({names})")
            else:
                names = ", ".join(sorted(chess.square_name(s) for s in extra or seen))
                self._set("mismatch", f"Board doesn't match the game — check {names}")
            return

        if g["phase"] != "human_turn":
            self._set("watching", g.get("status", ""))
            return
        board = chess.Board(g["fen"])
        res = match_move_from_changes(board, self.scores, threshold=CHANGE_T)
        if res.status is DetectionStatus.NO_CHANGE:
            self.candidate = None
            self._set("watching", "Watching the board — your move")
        elif res.status is DetectionStatus.OK:
            uci, now = res.move.uci(), time.monotonic()
            if not self.candidate or self.candidate[0] != uci:
                self.candidate = (uci, now)              # must persist ~0.4 s before we act
                self._set("thinking", f"Looks like {board.san(res.move)}…")
            elif now - self.candidate[1] >= 0.4:
                san = board.san(res.move)
                ok, msg = self._post_move(uci)
                if ok:
                    board.push(res.move)
                    self.ref, self.ref_key, self.ref_fen = warped, pos_key(board.fen()), board.fen()
                    self.last = {"uci": uci, "san": san, "t": time.time()}
                    self._set("watching", f"Saw {san}")
                else:
                    self._set("uncertain", f"Saw {san}, but the game refused it: {msg}")
                self.candidate = None
        else:
            names = ", ".join(chess.square_name(s) for s in res.changed_squares or [])
            why = {"occluded": "Something is covering the board",
                   "ambiguous": "Can't tell which move that was",
                   "invalid": "That change isn't a legal move"}[res.status.value]
            self._set("uncertain", f"{why} ({names}) — fix the board or press Re-sync")

    def overlay(self, frame):
        img = frame.copy()
        if self.warp is not None:
            ov = img.copy()
            for sq in chess.SQUARES:
                if self.scores[sq] > CHANGE_T and self.state not in ("motion", "robot"):
                    cv2.fillPoly(ov, [self.warp.square_polygon(sq)], (0, 200, 255))
            img = cv2.addWeighted(ov, 0.35, img, 0.65, 0)
            for i in range(9):
                p = self.warp.to_image([[i * 80, 0], [i * 80, 640], [0, i * 80], [640, i * 80]]).astype(int)
                cv2.line(img, tuple(p[0]), tuple(p[1]), (255, 200, 120), 1, cv2.LINE_AA)
                cv2.line(img, tuple(p[2]), tuple(p[3]), (255, 200, 120), 1, cv2.LINE_AA)
            cv2.polylines(img, [self.warp.corners.astype(np.int32)], True, (90, 180, 255), 2, cv2.LINE_AA)
            for name, sq in (("a1", chess.A1), ("h8", chess.H8)):
                x, y = self.warp.square_center(sq)
                cv2.putText(img, name, (x - 12, y + 6), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (90, 180, 255), 2, cv2.LINE_AA)
        return img

    def run(self):
        threading.Thread(target=self._poll_game, daemon=True).start()
        period, last_t, times = 1.0 / self.fps, 0.0, []
        while True:
            frame = self.cam.read()
            if frame is None:
                self._set("offline", f"No image from {self.cam.name}")
                time.sleep(0.2)
                continue
            now = time.monotonic()
            if now - last_t < period:
                continue
            last_t = now
            times = [t for t in times if now - t < 2.0] + [now]
            with self.lock:
                try:
                    self.step(frame)
                except Exception as e:  # keep the camera alive whatever happens
                    self._set("uncertain", f"Vision error: {e}")
                img = self.overlay(frame)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 72])
            if ok:
                self.jpeg = buf.tobytes()
            self.frame_size = (frame.shape[1], frame.shape[0])
            self.real_fps = round(len(times) / 2.0, 1)

    def status(self) -> dict:
        sim = self.cam.world if isinstance(self.cam, SimCamera) else None
        return {
            "state": self.state, "message": self.message, "camera": self.cam.name,
            "calibrated": self.warp is not None, "fps": self.real_fps,
            "frame": {"w": self.frame_size[0], "h": self.frame_size[1]},
            "motion": round(self.gate.motion, 4), "last": self.last,
            "changed": [chess.square_name(s) for s in chess.SQUARES if self.scores[s] > CHANGE_T],
            "sim": {"autoplay": sim.autoplay, "status": sim.status} if sim else None,
        }


def make_handler(node: VisionNode):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj).encode(), "application/json")

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(min(n, 65536))) if n else {}
            except json.JSONDecodeError:
                return {}

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/frame.jpg":
                if node.jpeg is None:
                    return self._json(503, {"ok": False, "message": "no frame yet"})
                return self._send(200, node.jpeg, "image/jpeg")
            if path == "/status":
                return self._json(200, node.status())
            self._json(404, {"error": "not found"})

        def do_POST(self):
            data = self._body()
            if self.path == "/calibrate":
                try:
                    node.calibrate(data["corners"])
                except (KeyError, ValueError, TypeError) as e:
                    return self._json(400, {"ok": False, "message": f"bad corners: {e}"})
                return self._json(200, {"ok": True, "message": "Board corners saved"})
            if self.path == "/resync":
                node.resync()
                return self._json(200, {"ok": True, "message": "Re-synced: the current board is the reference"})
            if self.path == "/sim":
                if not isinstance(node.cam, SimCamera):
                    return self._json(400, {"ok": False, "message": "not a simulated camera"})
                node.cam.world.autoplay = bool(data.get("autoplay", True))
                return self._json(200, {"ok": True})
            self._json(404, {"error": "not found"})

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", default="sim", help='"sim", "tm", a device index (0) or a path/URL')
    ap.add_argument("--game", default="http://127.0.0.1:8765")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--fps", type=float, default=12.0)
    ap.add_argument("--settle", type=float, default=1.0, help="seconds the board must be still")
    args = ap.parse_args()

    if args.camera == "sim":
        cam = SimCamera(args.game)
    elif args.camera == "tm":
        cam = TMSnapshotCamera()
    else:
        cam = OpenCVCamera(int(args.camera) if args.camera.isdigit() else args.camera)
    node = VisionNode(cam, args.game, fps=args.fps, settle_s=args.settle)
    threading.Thread(target=node.run, daemon=True).start()
    print(f"RoboChess vision on http://{args.host}:{args.port}  ({cam.name})")
    ThreadingHTTPServer((args.host, args.port), make_handler(node)).serve_forever()


if __name__ == "__main__":
    main()
