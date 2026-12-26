"""Simulated overhead camera: a rendered board seen in perspective, with a virtual hand
(human) and arm (robot) physically moving pieces. Used to develop and test the vision
pipeline without hardware: the vision code only ever sees pixels.

SimWorld keeps the *physical* board in sync with the game server:
  - robot moves (pushed by the game server) are carried out by a virtual arm;
  - human moves typed/clicked in the app are carried out by the virtual hand;
  - with autoplay on, the virtual human also *invents* its own moves (engine hint) and
    plays them on the board only. The game server learns about them via vision.
"""
from __future__ import annotations

import json
import math
import random
import threading
import time
import urllib.request

import chess
import cv2
import numpy as np

from ..core.move_planner import GRAVEYARD, RESERVE, plan_move

BOARD = 640
SQ = BOARD // 8
M = 150                         # margin around the board on the rendering canvas
CANVAS = BOARD + 2 * M
FRAME_W, FRAME_H = 1280, 720
# where the outer corners a1, h1, h8, a8 land in the camera frame (slightly angled view)
FRAME_CORNERS = [(392, 668), (936, 652), (884, 128), (438, 142)]

LIGHT, DARK = (232, 236, 238), (38, 38, 42)          # BGR, like the lab's black/white board
WHITE_PC, BLACK_PC = (205, 228, 240), (30, 30, 34)    # ivory / black pieces
SKIN, ARM, ARM_BAND = (120, 158, 212), (96, 98, 108), (40, 150, 240)
TABLE = (52, 46, 40)


def square_xy(sq: int) -> tuple[float, float]:
    f, r = chess.square_file(sq), chess.square_rank(sq)
    return M + f * SQ + SQ / 2, M + (7 - r) * SQ + SQ / 2


def location_xy(loc: str) -> tuple[float, float]:
    if loc == GRAVEYARD:
        return M + BOARD + 75, M + BOARD / 2 + random.uniform(-120, 120)
    if loc == RESERVE:
        return M - 75, M + BOARD / 2
    return square_xy(chess.parse_square(loc))


class SimWorld:
    def __init__(self, game_url: str = "http://127.0.0.1:8765", autoplay: bool = False,
                 think_s: float = 2.5, seed: int | None = None):
        self.game_url = game_url
        self.autoplay = autoplay
        self.think_s = think_s
        self.rng = random.Random(seed)
        self.lock = threading.Lock()
        self.board = chess.Board()                      # logical position the physical board is at
        self.pieces: dict[int, str] = self._pieces_of(self.board)   # physical: square -> symbol
        self.actor = None                               # {"kind","x","y","carry"}
        self.game_id = None
        self.pending: str | None = None        # human move made on the board, not yet seen by vision
        self.status = "idle"
        self._stop = threading.Event()
        self.corners = self._frame_corners()
        H_src = np.float32([[M, M + BOARD], [M + BOARD, M + BOARD], [M + BOARD, M], [M, M]])
        self._H = cv2.getPerspectiveTransform(H_src, np.float32(FRAME_CORNERS))
        self._light = self._lighting()

    # ------------------------------------------------------------------ rendering
    @staticmethod
    def _pieces_of(board: chess.Board) -> dict[int, str]:
        return {sq: p.symbol() for sq, p in board.piece_map().items()}

    @staticmethod
    def _frame_corners():
        return [list(map(float, c)) for c in FRAME_CORNERS]

    def _lighting(self) -> np.ndarray:
        yy, xx = np.mgrid[0:FRAME_H, 0:FRAME_W].astype(np.float32)
        g = 0.88 + 0.16 * (1 - ((xx - 500) ** 2 + (yy - 300) ** 2) / (900 ** 2))
        return np.clip(g, 0.75, 1.05)[..., None]

    def _draw_piece(self, img, x, y, sym):
        white = sym.isupper()
        fill = WHITE_PC if white else BLACK_PC
        edge = (60, 60, 60) if white else (150, 150, 150)
        r = int(SQ * 0.34)
        cv2.circle(img, (int(x), int(y)), r, fill, -1, cv2.LINE_AA)
        cv2.circle(img, (int(x), int(y)), r, edge, 2, cv2.LINE_AA)
        inner = {"p": 0.35, "n": 0.55, "b": 0.5, "r": 0.6, "q": 0.7, "k": 0.75}[sym.lower()]
        cv2.circle(img, (int(x), int(y)), int(r * inner), edge, 2, cv2.LINE_AA)
        cv2.putText(img, sym.upper(), (int(x) - 9, int(y) + 9), cv2.FONT_HERSHEY_SIMPLEX, 0.75, edge, 2, cv2.LINE_AA)

    def _draw_actor(self, img, a):
        x, y = int(a["x"]), int(a["y"])
        if a["carry"]:
            self._draw_piece(img, x, y - 6, a["carry"])
        if a["kind"] == "hand":   # forearm from the human's side (bottom), palm over the square
            pts = np.int32([[x - 34, y + 20], [x + 34, y + 20], [x + 90, CANVAS + 40], [x - 50, CANVAS + 40]])
            cv2.fillPoly(img, [pts], SKIN, cv2.LINE_AA)
            cv2.ellipse(img, (x, y + 4), (42, 54), 0, 0, 360, SKIN, -1, cv2.LINE_AA)
            for dx in (-26, -9, 9, 26):
                cv2.ellipse(img, (x + dx, y - 44), (8, 22), 0, 0, 360, SKIN, -1, cv2.LINE_AA)
        else:                      # robot arm from the robot's side (top)
            cv2.rectangle(img, (x - 26, -40), (x + 26, y - 20), ARM, -1)
            cv2.rectangle(img, (x - 26, y - 60), (x + 26, y - 46), ARM_BAND, -1)
            cv2.rectangle(img, (x - 32, y - 22), (x - 18, y + 26), ARM, -1)
            cv2.rectangle(img, (x + 18, y - 22), (x + 32, y + 26), ARM, -1)

    def render(self, noise: float = 2.5) -> np.ndarray:
        canvas = np.full((CANVAS, CANVAS, 3), TABLE, np.uint8)
        cv2.rectangle(canvas, (M - 14, M - 14), (M + BOARD + 14, M + BOARD + 14), (150, 150, 155), -1)
        for sq in chess.SQUARES:
            f, r = chess.square_file(sq), chess.square_rank(sq)
            x0, y0 = M + f * SQ, M + (7 - r) * SQ
            cv2.rectangle(canvas, (x0, y0), (x0 + SQ, y0 + SQ), DARK if (f + r) % 2 == 0 else LIGHT, -1)
        with self.lock:
            pieces = dict(self.pieces)
            actor = dict(self.actor) if self.actor else None
        for sq, sym in pieces.items():
            self._draw_piece(canvas, *square_xy(sq), sym)
        if actor:
            self._draw_actor(canvas, actor)
        frame = cv2.warpPerspective(canvas, self._H, (FRAME_W, FRAME_H), borderValue=TABLE)
        frame = frame.astype(np.float32) * self._light * self.rng.uniform(0.985, 1.015)
        if noise:
            frame += np.random.normal(0, noise, frame.shape).astype(np.float32)
        return np.clip(frame, 0, 255).astype(np.uint8)

    # ------------------------------------------------------------------ physical motion
    def _glide(self, kind, x0, y0, x1, y1, dur, carry=None):
        steps = max(2, int(dur * 40))
        for i in range(1, steps + 1):
            if self._stop.is_set():
                return
            t = i / steps
            t = t * t * (3 - 2 * t)                     # ease in/out
            with self.lock:
                self.actor = {"kind": kind, "x": x0 + (x1 - x0) * t, "y": y0 + (y1 - y0) * t, "carry": carry}
            time.sleep(dur / steps)

    def perform(self, move: chess.Move, kind: str) -> None:
        """Physically play `move` with the hand ('hand') or the robot arm ('arm')."""
        board = self.board
        steps = plan_move(board, move)
        home = (M + BOARD / 2 + self.rng.uniform(-80, 80), CANVAS + 60) if kind == "hand" else (M + BOARD / 2, -60)
        x, y = home
        speed = 1.0 if kind == "hand" else 0.8
        for st in steps:
            px, py = location_xy(st.pick)
            self._glide(kind, x, y, px, py, 0.55 * speed)
            time.sleep(0.12)
            with self.lock:
                carry = st.piece
                if st.pick not in (GRAVEYARD, RESERVE):
                    self.pieces.pop(chess.parse_square(st.pick), None)
            qx, qy = location_xy(st.place)
            self._glide(kind, px, py, qx, qy, 0.6 * speed, carry=carry)
            time.sleep(0.1)
            with self.lock:
                if st.place not in (GRAVEYARD, RESERVE):
                    self.pieces[chess.parse_square(st.place)] = carry
            x, y = qx, qy
        self._glide(kind, x, y, *home, 0.5 * speed)
        with self.lock:
            self.actor = None
            board.push(move)
            self.pieces = self._pieces_of(board)          # snap to the exact final position

    # ------------------------------------------------------------------ game sync
    def _get(self, path):
        with urllib.request.urlopen(self.game_url + path, timeout=2) as r:
            return json.load(r)

    def _post(self, path, body=None):
        req = urllib.request.Request(self.game_url + path, data=json.dumps(body or {}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            return json.load(e)

    def run(self) -> None:
        human_ready_at = None
        while not self._stop.is_set():
            time.sleep(0.2)
            try:
                s = self._get("/api/state")
            except OSError:
                self.status = "game server offline"
                continue
            server_moves = s["uci_moves"]
            mine = [m.uci() for m in self.board.move_stack]
            if self.pending:
                if server_moves[:len(mine)] == mine:
                    self.pending = None                      # vision noticed it: the server caught up
                elif server_moves == mine[:-1] and s["game_id"] == self.game_id:
                    self.status = "waiting for the camera to notice the move"
                    continue
            if s["game_id"] != self.game_id or server_moves[:len(mine)] != mine:
                # new game / takeback: reset the physical board instantly
                b = chess.Board()
                for u in server_moves:
                    b.push_uci(u)
                with self.lock:
                    self.board, self.pieces, self.actor = b, self._pieces_of(b), None
                self.game_id = s["game_id"]
                self.pending = None
                human_ready_at = None
                continue
            if len(server_moves) > len(mine):
                mv = chess.Move.from_uci(server_moves[len(mine)])
                kind = "arm" if self.board.turn == chess.BLACK else "hand"
                self.status = "robot arm moving" if kind == "arm" else "hand copying your app move"
                self.perform(mv, kind)
                human_ready_at = None
                continue
            if s["phase"] == "human_turn" and self.autoplay and not self.board.is_game_over():
                now = time.monotonic()
                if human_ready_at is None:
                    human_ready_at = now + self.think_s
                    self.status = "virtual human thinking"
                elif now >= human_ready_at:
                    res = self._post("/api/hint")
                    uci = (res.get("hint") or {}).get("uci") if res.get("ok") else None
                    mv = chess.Move.from_uci(uci) if uci else self.rng.choice(list(self.board.legal_moves))
                    self.status = f"virtual human plays {self.board.san(mv)}"
                    self.perform(mv, "hand")                 # board only: vision must notice it
                    self.pending = mv.uci()
                    human_ready_at = None
            else:
                self.status = "waiting"

    def start(self) -> "SimWorld":
        threading.Thread(target=self.run, daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()
