"""Receive images from the TM5 built-in wrist camera (TMvision "External Detection").

  python3 -m robochess.tm_camera_server            # listens on 0.0.0.0:6189
  python3 -m robochess.tm_camera_server --out ~/Robotics\\ Lab/robochess/captures

TMflow pushes each camera frame to us as a multipart POST to
  http://<laptop-ip>:6189/api/DET?model_id=<name>
and expects a JSON reply. We save the frame as captures/latest.jpg (+ a
timestamped copy) and answer "success" with no detections, so the TMflow
project carries on. Same protocol as tmr_ros2's image_talker, but stdlib only
(no Flask / waitress / ROS needed).
"""
from __future__ import annotations

import argparse
import cgi
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DEFAULT_OUT = Path(__file__).resolve().parents[4] / "captures"


def image_size(data: bytes) -> tuple[int, int]:
    """Width/height of the received image (falls back to the TM camera's 2592x1944)."""
    try:
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_8)
        if img is not None:
            return img.shape[1] * 8, img.shape[0] * 8
    except ImportError:
        pass
    return 2592, 1944


KEEP = 50   # TMflow streams a frame every ~1.5 s while a vision job is being edited


def prune(out: Path, keep: int = KEEP) -> None:
    """Keep only the newest `keep` timestamped copies (latest.* is always kept)."""
    copies = sorted(out.glob("tmcam_*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in copies[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def make_handler(out: Path):
    out.mkdir(parents=True, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def _json(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            print(f"[{time.strftime('%H:%M:%S')}] {self.client_address[0]} {fmt % args}")

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/api":
                return self._json({"result": "api", "message": "running"})
            if path == "/api/status":
                return self._json({"result": "status", "message": "im ok"})
            self._json({"result": "fail", "message": "wrong request"}, 404)

        def do_POST(self):
            url = urlparse(self.path)
            method = url.path.rsplit("/", 1)[-1]
            if not parse_qs(url.query).get("model_id"):
                return self._json({"message": "fail", "result": "model_id required"})
            form = cgi.FieldStorage(fp=self.rfile, headers=self.headers,
                                    environ={"REQUEST_METHOD": "POST",
                                             "CONTENT_TYPE": self.headers.get("Content-Type", "")})
            if "file" not in form:
                return self._json({"message": "fail", "result": "no file"})
            data = form["file"].file.read()
            ext = ".png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ".bmp" if data[:2] == b"BM" else ".jpg"
            stamp = time.strftime("%Y%m%d_%H%M%S")
            (out / f"latest{ext}").write_bytes(data)
            (out / f"tmcam_{stamp}{ext}").write_bytes(data)
            print(f"   saved {len(data)} bytes -> {out / ('latest' + ext)}")
            prune(out)
            if method == "CLS":
                return self._json({"message": "success", "result": "OK", "score": 1.0})
            # TMflow treats "nothing found" as a failed Find (warning on save, and the Vision
            # node takes its fail path). We only need the picture, so report one object,
            # "board", centred in the image, so the Vision node always succeeds.
            w, h = image_size(data)
            return self._json({"message": "success", "result": None, "annotations": [{
                "box_cx": w // 2, "box_cy": h // 2, "box_w": int(w * 0.6), "box_h": int(h * 0.6),
                "label": "board", "score": 0.99, "rotation": 0}]})

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=6189)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    print(f"TM camera receiver on {args.host}:{args.port}, saving to {args.out}")
    ThreadingHTTPServer((args.host, args.port), make_handler(args.out)).serve_forever()


if __name__ == "__main__":
    main()
