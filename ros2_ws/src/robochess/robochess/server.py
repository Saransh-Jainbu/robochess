"""RoboChess game server: owns the game and exposes a JSON API for the Go dashboard.

  python3 -m robochess.server                    # 127.0.0.1:8765, simulated arm
  python3 -m robochess.server --skill 5 --arm-step 0.15

API (JSON unless noted):
  GET  /api/state                -> full snapshot (see Game.snapshot)
  GET  /api/pgn                  -> PGN text of the current game (text/plain)
  POST /api/move   {"text", "source"} -> human move: 'e2e4', 'Nf3', 'knight to f3'
  POST /api/new    {"skill"}     -> new game (skill 0..20 optional)
  POST /api/undo                 -> take back the last full move (sim / testing)
  POST /api/hint                 -> engine suggestion for the human
  POST /api/resign               -> human resigns
  POST /api/pause  {"paused"}    -> pause / resume the robot (error recovery)
  POST /api/handdone             -> the stopped move was finished by hand: record it and carry on
  GET  /api/tts?text=...         -> robot voice as WAV (Piper), 503 if unavailable

The camera and voice nodes post to /api/move with their own `source`, so the
dashboard shows every input in one log. Stdlib only.
"""
from __future__ import annotations

import argparse
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import contextlib
import chess
import cv2
import numpy as np
import chess.pgn

from .cli import read_human_move
from .core.arm import DryRunArm
from .core.board_geometry import BoardGeometry
from .core.game import ChessGame, EngineConfig, describe_move
from .core.move_planner import plan_move
from .tts import DEFAULT_VOICE, DEFAULT_VOICE_DIR, Speech

DEFAULT_BOARD = Path(__file__).resolve().parent.parent / "config" / "board.yaml"


class SimArm(DryRunArm):
    """Dry-run arm that takes real time per motion step, so the UI can show progress."""

    def __init__(self, geometry: BoardGeometry, step_s: float):
        super().__init__(geometry, verbose=False)
        self.step_s = step_s

    def move_to(self, xyz, rpy, linear=False):
        super().move_to(xyz, rpy, linear)
        time.sleep(self.step_s)

    def gripper(self, close):
        super().gripper(close)
        time.sleep(self.step_s)


def play_locally(speech, text: str) -> None:
    """Say `text` through the laptop speakers (paplay/aplay), independent of any browser audio policy."""
    import shutil, subprocess, tempfile
    player = shutil.which("paplay") or shutil.which("aplay")
    audio = speech.wav(text) if speech else None
    if not player or audio is None:
        return
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(audio)
    try:
        subprocess.run([player, f.name], timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        Path(f.name).unlink(missing_ok=True)


class Game:
    swap_check = False          # "pieces look swapped" warning: off unless the server is started with --swap-check
    """Thread-safe wrapper: HTTP threads read state while the robot thread moves."""

    def __init__(self, cfg: EngineConfig, geometry: BoardGeometry | None, arm_step_s: float = 0.0,
                 speech: Speech | None = None, real_arm=None, state_path: Path | None = None):
        self.state_path = state_path     # the game is saved here after every change (real arm only)
        self._saved_key = None
        self._refs = {}
        self.pieces_status = {"checked": False, "bad": []}
        self.cfg = cfg
        self.real_arm = real_arm
        self.speech = speech
        self.geometry = geometry
        self.arm_step_s = arm_step_s
        self.lock = threading.RLock()
        self.engine_lock = threading.Lock()
        self.log: list[dict] = []
        self.paused = False
        self._pending = None        # (kind, game, move, san) of the move the arm is carrying out, for "done by hand"
        self._last_camera_msg = ""
        self._seen_move = None
        self.alert = None               # {text, squares, until}: shown in the app while it applies
        self._bad_sig = None            # changed squares of an illegal-looking board, and how many scans in a row
        self._bad_count = 0
        self.game_id = 0
        self.voice_mode = False         # Voice Mode: moves are spoken and the arm plays them for the human
        self.voice_heard = ""
        self.voice_error = ""
        self._listener = None
        self._mute_until = 0.0
        self._swap_sig, self._swap_count = None, 0      # piece-appearance check state
        self._say_queue: list[str] = []
        self._say_lock = threading.Lock()
        self._say_running = False
        self.human_white = True         # which side the human plays (the robot takes the other)
        self.game: ChessGame | None = None
        self._new_game_locked()
        self._restore()
        self._ready = True              # from here on every change is saved (not before: it would overwrite the file)
        if real_arm is not None:
            threading.Thread(target=self._auto_scan_loop, daemon=True).start()

    # ----- helpers (call with lock held) -----
    def _set_alert(self, text: str, squares=(), seconds: float | None = None) -> None:
        self.alert = {"text": text, "squares": [chess.square_name(q) if isinstance(q, int) else q for q in squares],
                      "until": time.time() + seconds if seconds else None}

    def _event(self, source: str, text: str) -> None:
        self.log.append({"t": time.strftime("%H:%M:%S"), "source": source, "text": text})
        del self.log[:-200]
        try:
            self._autosave()
        except Exception:
            pass

    def _new_game_locked(self) -> None:
        self._pending = None
        self._ref_fen = None            # forget what the pieces looked like
        if self.game:
            self.game.close()
        self.game = ChessGame(chess.BLACK if self.human_white else chess.WHITE, self.cfg)
        self.game.start_engine()
        if self.real_arm is not None:
            self.arm = self.real_arm
        elif self.geometry is None:
            self.arm = None
        elif self.arm_step_s > 0:
            self.arm = SimArm(self.geometry, self.arm_step_s)
        else:
            self.arm = DryRunArm(self.geometry, verbose=False)
        self.game_id += 1
        self.phase = "human_turn"   # human_turn | robot_thinking | robot_moving | paused | game_over
        self.result = ""
        self.last_robot_say = ""
        self.actions: list[str] = []
        self.action_index = -1
        self.hint: dict | None = None
        self._event("system", f"New game — {self.game.engine_name}, skill {self.cfg.skill_level}")

    # ----- persistence: the game always knows what is where, even across a restart -----
    def _autosave(self) -> None:
        """Write the position, the moves and what each piece looked like (atomically, only when changed)."""
        if self.state_path is None or self.game is None or not getattr(self, "_ready", False):
            return
        b = self.game.board
        pend = [self._pending[0], self._pending[2].uci()] if self._pending and self.phase == "paused" else None
        key = (self.game_id, b.root().fen(), tuple(m.uci() for m in b.move_stack), self._ref_fen, id(self._refs), tuple(pend or ()))
        if key == self._saved_key:
            return
        import base64
        refs = {}
        if getattr(self, "_ref_fen", None) and self._refs:
            for n, c in self._refs.items():
                ok, buf = cv2.imencode(".png", c)
                if ok:
                    refs[n] = base64.b64encode(buf.tobytes()).decode()
        data = {"root_fen": b.root().fen(), "moves": [m.uci() for m in b.move_stack],
                "skill": self.cfg.skill_level, "human": "white" if self.human_white else "black", "ref_fen": getattr(self, "_ref_fen", None), "refs": refs, "geo": self._geo_stamp(),
                "pending": pend, "saved": time.strftime("%Y-%m-%d %H:%M:%S")}
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(self.state_path)
        self._saved_key = key

    def _geo_stamp(self):
        g = self.geometry
        return None if g is None else [round(v, 1) for v in (*g.a1[:2], *g.h1[:2], *g.a8[:2])]

    def _refs_still_valid(self, saved) -> bool:
        """The remembered pictures only match if the board hasn't moved since (a few mm shifts every crop)."""
        now = self._geo_stamp()
        return bool(saved and now and max(abs(a - b) for a, b in zip(saved, now)) < 1.5)

    def _restore(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        import base64
        try:
            d = json.loads(self.state_path.read_text())
            board = chess.Board(d["root_fen"])
            for uci in d["moves"]:
                board.push_uci(uci)
        except Exception as e:                           # a damaged file must never stop the game starting
            self._event("system", f"Saved game could not be loaded ({e}); starting fresh")
            return
        with self.lock:
            self.cfg.skill_level = int(d.get("skill", self.cfg.skill_level))
            self.human_white = d.get("human", "white") != "black"
            self.game.robot_color = chess.BLACK if self.human_white else chess.WHITE
            self.game.board = board
            if d.get("ref_fen") and d.get("refs") and self._refs_still_valid(d.get("geo")):
                self._refs = {n: cv2.imdecode(np.frombuffer(base64.b64decode(v), np.uint8), cv2.IMREAD_GRAYSCALE)
                              for n, v in d["refs"].items()}
                self._ref_fen = d["ref_fen"]
            self._event("system", f"Game restored from {d.get('saved', 'disk')}: {len(d['moves'])} moves")
            if not self._finish_if_over() and board.turn == self.game.robot_color:
                self.paused = True                       # the arm may have been mid-move: check the board first
                self.phase = "paused"
                self._set_alert("Game restored. It is the robot's move - check the board, then press Resume.")
            pend = d.get("pending")
            if pend and self.phase == "paused":              # the arm had stopped halfway through a move: "Done by hand" still works
                try:
                    mv = chess.Move.from_uci(pend[1])
                    if mv in board.legal_moves:
                        self._pending = (pend[0], self.game, mv, board.san(mv))
                        self.last_robot_say = describe_move(board, mv)
                except (ValueError, IndexError):
                    pass
            self._saved_key = None

    def _finish_if_over(self) -> bool:
        if self.game.board.is_game_over():
            self.phase = "game_over"
            self.result = self.game.status()
            self._event("system", self.result)
            return True
        return False

    # ----- actions -----
    def new_game(self, skill: int | None, fen: str | None = None, human_color: str | None = None) -> None:
        with self.lock:
            if skill is not None:
                self.cfg.skill_level = max(0, min(20, int(skill)))
            if human_color in ("white", "black"):
                self.human_white = human_color == "white"
            self._new_game_locked()
            if fen:                                    # continue from a position that is already on the board
                self.game.board.set_fen(fen)
                self._event("system", "Position set from FEN")
            self._event("system", f"You play {'White' if self.human_white else 'Black'}")
            if not self._finish_if_over() and self.game.board.turn == self.game.robot_color:
                self._start_robot_turn()               # the robot has the first move

    def set_paused(self, paused: bool) -> None:
        with self.lock:
            if paused == self.paused:
                return
            self.paused = paused
            self._event("system", "Robot paused" if paused else "Robot resumed")
            if not paused and self.phase == "paused":
                self._start_robot_turn()

    def can_finish_by_hand(self) -> bool:
        p = self._pending
        return bool(p and self.phase == "paused" and p[1] is self.game)

    def finish_by_hand(self) -> tuple[bool, str]:
        """The arm stopped part-way through a move and the person finished it on the board:
        record the move as played and carry on. The arm is not moved."""
        with self.lock:
            if not self.can_finish_by_hand():
                return False, "There is no stopped move to finish"
            kind, game, mv, san = self._pending
            self._pending = None
            self.paused = False
            self.action_index = len(self.actions)
            if kind == "robot":
                game.push_robot(mv)
                self._event("robot", f"{self.last_robot_say} (finished by hand)")
            else:
                game.push_human(mv)
                self._event("you", f"You play {san} (finished by hand)")
            self._ref_fen = None
            self._bad_sig, self._bad_count = None, 0
            self.alert = None
            self._autosave()
            if self._finish_if_over():
                return True, "Move recorded"
            if game.board.turn == game.robot_color:
                self._start_robot_turn()
            else:
                self.phase = "human_turn"
            return True, "Move recorded"

    def human_move(self, text: str, source: str = "dashboard") -> tuple[bool, str]:
        with self.lock:
            if self.phase == "game_over":
                return False, "The game is over — start a new game"
            if self.game.board.turn == self.game.robot_color:
                return False, "Wait — it's the robot's turn"
            mv = read_human_move(self.game.board, text)
            if mv is None:
                self._event(source, f"✗ “{text}” — not a legal move")
                self._set_alert(f"“{text}” isn't a legal move", seconds=8)
                if self.real_arm is not None:
                    self._say("That isn't a legal move.")
                return False, f"“{text}” isn't a legal move here"
            san = self.game.board.san(mv)
            self.game.push_human(mv)
            self.hint = None
            self.actions, self.action_index = [], -1
            self._event(source, f"You play {san}")
            if not self._finish_if_over():
                self._start_robot_turn()
            return True, san

    def undo(self) -> tuple[bool, str]:
        with self.lock:
            if self.phase in ("robot_thinking", "robot_moving"):
                return False, "Wait until the robot has finished its move"
            stack = self.game.board.move_stack
            if not stack:
                return False, "Nothing to take back"
            n = 2 if self.game.board.turn != self.game.robot_color and len(stack) >= 2 else 1
            for _ in range(n):
                self.game.board.pop()
            self.phase, self.result, self.hint, self.last_robot_say = "human_turn", "", None, ""
            self.actions, self.action_index = [], -1
            self._event("system", "Took back the last move — reset the physical board to match")
            if self.game.board.turn == self.game.robot_color:
                self._start_robot_turn()
            return True, "Move taken back"

    def resign(self) -> tuple[bool, str]:
        with self.lock:
            if self.phase == "game_over":
                return False, "The game is already over"
            self.phase, self.result = "game_over", f"You resigned — {'Black' if self.human_white else 'White'} wins"
            self._event("system", self.result)
            return True, self.result

    def get_hint(self) -> tuple[bool, dict | str]:
        with self.lock:
            if self.phase != "human_turn":
                return False, "Hints are available on your turn"
            board = self.game.board.copy()
            game = self.game
        with self.engine_lock:
            mv, ev = game.analyse(0.4)
        if mv is None:
            return False, "No engine available for hints"
        with self.lock:
            if game is not self.game or self.game.board.fen() != board.fen():
                return False, "The position changed — try again"
            self.hint = {"uci": mv.uci(), "san": board.san(mv)}
            if ev:
                self.game.last_eval = ev
            self._event("system", f"Hint: {self.hint['san']}")
            return True, self.hint

    def _start_robot_turn(self) -> None:
        if self.paused:
            self.phase = "paused"
            return
        self.phase = "robot_thinking"
        threading.Thread(target=self._robot_turn, args=(self.game,), daemon=True).start()

    def _run_arm(self, game: ChessGame, board_before: chess.Board, actions) -> bool:
        """Let the arm carry out `actions` (outside the game lock). False if it failed or the game changed."""
        if hasattr(self.arm, "set_board"):
            self.arm.set_board(board_before)
        motion = getattr(self.arm, "lock", None) or threading.RLock()    # keep scans out of the middle of a move
        try:
            with motion:
                for i, a in enumerate(actions):
                    with self.lock:
                        if game is not self.game:
                            return False
                        self.action_index = i
                    if self.arm:
                        self.arm.pick(a.pick, a.piece)
                        self.arm.place(a.place, a.piece)
                if self.arm:
                    self.arm.home()
        except Exception as e:                 # arm refused or failed: stop, don't guess the board state
            with self.lock:
                if game is self.game:
                    self.paused = True
                    self.phase = "paused"
                    self._event("system", f"Arm stopped: {e}. Check the board, then resume.")
                    self._autosave()
            return False
        return True

    # ----- Voice Mode: you SAY the move, the arm plays it for you, then the robot answers -----
    def _say(self, text: str) -> None:
        """Queue `text` for the laptop speakers. One voice at a time: each message waits for the previous
        one to finish. The microphone is muted while we talk so we don't hear ourselves."""
        if self.speech is None:
            return
        with self._say_lock:
            if text in self._say_queue:                     # same message already waiting: don't pile up
                return
            self._say_queue.append(text)
            if not self._say_running:
                self._say_running = True
                threading.Thread(target=self._say_worker, daemon=True).start()

    def _say_worker(self) -> None:
        while True:
            with self._say_lock:
                if not self._say_queue:
                    self._say_running = False
                    return
                text = self._say_queue.pop(0)
            self._mute_until = time.time() + 600                # muted until this message has finished
            try:
                play_locally(self.speech, text)
            except Exception:
                pass
            self._mute_until = time.time() + 0.7                # a little tail for the room echo

    def set_voice(self, on: bool) -> tuple[bool, str]:
        with self.lock:
            if not on:
                self.voice_mode = False
                if self._listener:
                    self._listener.stop()
                    self._listener = None
                self._event("system", "Voice mode off - move the pieces yourself again")
                return True, "Voice mode off"
            self.voice_mode = True
            self.voice_error = ""
            from .listen import Listener
            self._listener = Listener(self.heard, is_muted=lambda: time.time() < self._mute_until)
            if not self._listener.start():
                self.voice_error = self._listener.error
                self._event("system", f"Voice mode on, but no microphone input: {self.voice_error}. Type moves in the box instead.")
            else:
                self._event("system", "Voice mode on - say your move, e.g. “e two to e four”")
            return True, "Voice mode on"

    def heard(self, text: str) -> None:
        if time.time() < self._mute_until or not self.voice_mode:
            return
        self.say_move(text)

    def say_move(self, text: str) -> tuple[bool, str]:
        from .core.voice_parser import parse_spoken_move
        with self.lock:
            if self.phase != "human_turn" or self.paused:
                return False, "Not your turn"
            game, board = self.game, self.game.board.copy()
            res = parse_spoken_move(text, board)
            self.voice_heard = text
            if not res.ok:
                from .core.voice_parser import looks_like_move
                self._event("voice", f"✗ “{text}” - {res.message}")
                if not looks_like_move(text):               # a cough or "thank you": don't answer it
                    return False, res.message
                self._say("Sorry, say that again." if not res.candidates else "Which one? " + res.message)
                return False, res.message
            mv, san = res.move, board.san(res.move)
            self.phase = "robot_moving"                     # the arm moves YOUR piece first
            actions = plan_move(board, mv)
            self.actions, self.action_index = [str(a) for a in actions], 0
            self.hint = None
            self._event("voice", f"“{text}” -> {san}")
            self._pending = ("human", game, mv, san)
        threading.Thread(target=self._arm_plays_human, args=(game, board, mv, san, actions), daemon=True).start()
        return True, san

    def _arm_plays_human(self, game: ChessGame, board: chess.Board, mv: chess.Move, san: str, actions) -> None:
        if not self._run_arm(game, board, actions):
            return
        with self.lock:
            if game is not self.game:
                return
            self._pending = None
            game.push_human(mv)
            self.action_index = len(actions)
            self._event("you", f"You play {san}")
            self._say(f"You play {san}")
            if not self._finish_if_over():
                self._start_robot_turn()

    def _robot_turn(self, game: ChessGame) -> None:
        with self.engine_lock:
            mv = game.best_robot_move()          # engine call outside the state lock
        with self.lock:
            if game is not self.game or self.phase != "robot_thinking":
                return
            board_before = game.board.copy()
            actions = plan_move(board_before, mv)
            self.phase = "robot_moving"
            self.actions = [str(a) for a in actions]
            self.action_index = 0
            self.last_robot_say = describe_move(board_before, mv)
            self._pending = ("robot", game, mv, board_before.san(mv))
        if self.speech:   # synthesize while the arm moves, so playback is instant afterwards
            threading.Thread(target=self.speech.wav, args=(self.last_robot_say,), daemon=True).start()
        if not self._run_arm(game, board_before, actions):
            return
        with self.lock:
            if game is not self.game:
                return
            self._pending = None
            game.push_robot(mv)
            self.action_index = len(actions)
            self._event("robot", self.last_robot_say)
            for a in actions:
                self._event("arm", str(a))
            self._say(self.last_robot_say)                         # announce through the laptop speakers
            if not self._finish_if_over():
                self.phase = "human_turn"

    CAL_IMAGE = None

    def calibrate_check(self, apply_it: bool) -> tuple[bool, dict]:
        """Photograph the table, find the board and plates; optionally save the result to board.yaml and
        use it straight away. Never while the robot is moving."""
        from . import auto_calibrate as ac
        from .take_photo import go_to_photo_pose, photo
        if self.real_arm is None:
            return False, {"message": "No camera: the game is on the simulated arm"}
        with self.lock:
            if self.phase in ("robot_thinking", "robot_moving"):
                return False, {"message": "Wait until the robot has finished its move"}
        with self.real_arm.lock:
            go_to_photo_pose(self.real_arm, self.real_arm.node, self.real_arm.geo)
            self.real_arm._cur_rz = None
            path = photo(self.real_arm, self.real_arm.node)
            res = ac.analyse(path, annotate=ac.REPO / "captures" / "calibration.jpg")
            if not res["ok"]:
                return False, {"message": res["error"], "result": res}
            res["applied"] = []
            if apply_it:
                res["applied"] = ac.apply(res, reviewed=True) or ["board position saved"]
                geo = BoardGeometry.from_yaml(ac.BOARD_YAML)
                self.geometry = geo
                self._ref_fen = None                     # the board moved: pictures taken before no longer line up
                self.real_arm.geo = geo
                if getattr(self.arm, "geo", None) is not None:
                    self.arm.geo = geo
            return True, {"message": "Calibration saved" if apply_it else "Calibration checked", "result": res}

    def _check_pieces(self, board: chess.Board) -> None:
        """The colours match the game, but are they still the same PIECES? Remember what every square
        looked like once the position was settled, and flag squares that changed (e.g. two swapped)."""
        from .vision.appearance import CHANGED_ABOVE, crops, distance, follow_light
        look = getattr(self.real_arm, "last_look", None)
        if look is None:
            return
        fen = board.board_fen()
        now = crops(look[0], look[1], list(board.piece_map()))
        if getattr(self, "_ref_fen", None) != fen:
            # Keep the old picture of every square whose piece is unchanged (so a swap made while the robot was
            # moving is still caught); only squares that moved, captured or newly filled get a fresh picture.
            keep = {}
            if getattr(self, "_ref_fen", None) and self._refs:
                try:
                    was = chess.Board(self._ref_fen + " w - - 0 1").piece_map()
                    keep = {chess.square_name(q): self._refs[chess.square_name(q)] for q, pc in was.items()
                            if board.piece_at(q) == pc and chess.square_name(q) in self._refs}
                except ValueError:
                    keep = {}
            self._ref_fen, self._refs, self._swap_sig, self._swap_count = fen, {**now, **keep}, None, 0
            self.pieces_status = {"checked": True, "bad": []}
            return
        dist = {n: distance(now[n], r) for n, r in self._refs.items() if n in now}
        bad = sorted(n for n, d in dist.items() if d > CHANGED_ABOVE)
        if len(bad) < 2:                                   # nothing swapped: keep up with slow lighting changes
            follow_light(self._refs, now, dist)
        self.pieces_status = {"checked": True, "bad": bad if len(bad) >= 2 else []}
        if len(bad) < 2:                                   # one odd square is a shadow or a nudge, not a swap
            self._swap_sig, self._swap_count = None, 0
            if self.alert and self.alert.get("kind") == "swap":
                self.alert = None
            return
        self._swap_count = self._swap_count + 1 if bad == self._swap_sig else 1
        self._swap_sig = bad
        if self._swap_count >= 3:
            sqs = " and ".join(bad[:4])
            if self._swap_count == 3:
                how = ", ".join(f"{n} {dist[n]:.0f}" for n in bad[:4])
                self._event("camera", f"Pieces look different on {sqs} (difference {how}; limit 11)")
                self._say(f"Some pieces look swapped on {sqs}. Please put them back.")
            self._set_alert(f"Pieces look swapped on {sqs}. Put them back.", bad)
            self.alert["kind"] = "swap"

    def scan_human_move(self) -> tuple[bool, str]:
        """Photograph the board and play the human's move if the picture shows a legal one."""
        from .core.move_detection import DetectionStatus, detect_move
        with self.lock:
            if self.real_arm is None:
                return False, "No camera: the game is on the simulated arm"
            if self.phase != "human_turn":
                return False, "It's not your turn"
            board = self.game.board.copy()
        try:
            with (getattr(self.real_arm, "lock", None) or contextlib.nullcontext()):
                with self.lock:
                    if self.phase != "human_turn" or self.game.board.fen() != board.fen():
                        return False, "The position changed during the scan"
                observed = self.real_arm.scan(board)
        except Exception as e:
            return False, f"Scan failed: {e}"
        res = detect_move(board, observed)
        if res.status == DetectionStatus.NO_CHANGE:
            return False, "I don't see a move yet"
        if res.status == DetectionStatus.OK:
            return self.human_move(res.move.uci(), source="camera")
        if res.status == DetectionStatus.AMBIGUOUS:
            return False, "More than one move fits: " + ", ".join(board.san(m) for m in res.candidates)
        with self.lock:
            self._set_alert("That move isn't legal. Put the pieces back.", res.changed_squares, seconds=10)
        self._say("That move isn't legal. Please put the pieces back.")
        return False, "That doesn't look like a legal move: " + ", ".join(chess.square_name(q) for q in res.changed_squares)

    def _auto_scan_loop(self) -> None:
        """While it's the human's turn, look at the board every few seconds and play the move once the
        same legal move has been seen twice in a row (a hand over the board never looks legal)."""
        from .core.move_detection import DetectionStatus, detect_move
        while True:
            time.sleep(0.3)
            try:
                with self.lock:
                    if self.phase != "human_turn" or self.paused:
                        self._seen_move = None
                        time.sleep(1.0)
                        continue
                    board = self.game.board.copy()
                with (getattr(self.real_arm, "lock", None) or contextlib.nullcontext()):
                    with self.lock:
                        if self.phase != "human_turn" or self.game.board.fen() != board.fen():
                            continue
                    observed = self.real_arm.scan(board)
                res = detect_move(board, observed)
                with self.lock:
                    self._autosave()
                    if res.status == DetectionStatus.NO_CHANGE and self.swap_check:
                        self._check_pieces(board)
                    if res.status == DetectionStatus.OK:
                        self._bad_sig, self._bad_count = None, 0
                        self.alert = None
                        mv = res.move.uci()
                        if mv == self._seen_move:
                            self._seen_move = None
                            if self.phase == "human_turn" and self.game.board.fen() == board.fen():
                                self.human_move(mv, source="camera")
                        else:
                            self._seen_move = mv
                    else:
                        self._seen_move = None
                        if res.status == DetectionStatus.INVALID:
                            sig = frozenset(res.changed_squares)
                            self._bad_count = self._bad_count + 1 if sig == self._bad_sig else 1
                            self._bad_sig = sig
                            if self._bad_count % 15 == 3:          # same illegal picture for ~6 s: say so (again every ~30 s)
                                sqs = " and ".join(chess.square_name(q) for q in sorted(sig)[:4])
                                self._event("camera", f"Illegal move: changes on {sqs}")
                                self._say(f"That move isn't legal. Please put the pieces back. I see changes on {sqs}.")
                            if self._bad_count >= 3:                  # keep the banner up while the board stays like that
                                self._set_alert("That move isn't legal. Put the pieces back.", sig)
                        else:
                            self._bad_sig, self._bad_count = None, 0
                            if not (res.status == DetectionStatus.NO_CHANGE and self.alert
                                    and self.alert.get("kind") == "swap"):
                                self.alert = None
                        msg = {DetectionStatus.NO_CHANGE: "", DetectionStatus.AMBIGUOUS: "camera: more than one move fits",
                               DetectionStatus.INVALID: "camera: the board doesn't match a legal move"}.get(res.status, "")
                        if msg and msg != self._last_camera_msg:
                            self._event("camera", msg)
                        self._last_camera_msg = msg
            except Exception as e:                                  # keep watching; log once per kind
                with self.lock:
                    msg = f"camera: {e}"
                    if msg != self._last_camera_msg:
                        self._event("camera", msg)
                    self._last_camera_msg = msg
                time.sleep(3.0)

    # ----- read -----
    def pgn(self) -> str:
        with self.lock:
            g = chess.pgn.Game.from_board(self.game.board)
            g.headers.update({"Event": "RoboChess", "Site": "NTU Intelligent Robot and Automation Lab",
                              "Date": time.strftime("%Y.%m.%d"), "White": "Human" if self.human_white else f"RoboChess TM5-900 ({self.game.engine_name}, skill {self.cfg.skill_level})",
                              "Black": f"RoboChess TM5-900 ({self.game.engine_name}, skill {self.cfg.skill_level})" if self.human_white else "Human"})
            if self.result.startswith("You resigned"):
                g.headers["Result"] = "0-1"
            out = io.StringIO()
            print(g, file=out, end="\n")
            return out.getvalue()

    def snapshot(self) -> dict:
        with self.lock:
            self._autosave()
            b = self.game.board
            squares = {chess.square_name(sq): (b.piece_at(sq).symbol() if b.piece_at(sq) else "")
                       for sq in chess.SQUARES}
            replay = self.game.board.root()        # games can start from a given position (FEN)
            san_moves, fens = [], [replay.fen()]
            for m in b.move_stack:
                san_moves.append(replay.san(m))
                replay.push(m)
                fens.append(replay.fen())
            king_sq = b.king(b.turn)
            return {
                "game_id": self.game_id,
                "fen": b.fen(),
                "squares": squares,
                "turn": "white" if b.turn == chess.WHITE else "black",
                "human_color": "white" if self.human_white else "black",
                "phase": self.phase,
                "paused": self.paused,
                "can_finish_by_hand": self.can_finish_by_hand(),
                "status": self.result or self.game.status(),
                "result": self.result,
                "in_check": b.is_check(),
                "check_square": chess.square_name(king_sq) if b.is_check() and king_sq is not None else "",
                "last_move": b.move_stack[-1].uci() if b.move_stack else "",
                "moves": san_moves,
                "uci_moves": [m.uci() for m in b.move_stack],
                "fens": fens,
                "legal_moves": [m.uci() for m in b.legal_moves] if self.phase == "human_turn" else [],
                "robot_say": self.last_robot_say,
                "actions": self.actions,
                "action_index": self.action_index,
                "hint": self.hint,
                "eval": self.game.last_eval,
                "engine": self.game.engine_name,
                "skill": self.cfg.skill_level,
                "arm": ("real" if self.real_arm is not None else "simulated" if isinstance(self.arm, SimArm) else "dry-run") if self.arm else "none",
                "tts": self.speech.name if self.speech else "",
                "alert": ({"text": self.alert["text"], "squares": self.alert["squares"]}
                          if self.alert and (self.alert["until"] is None or self.alert["until"] > time.time())
                          and self.phase == "human_turn" else None),
                "pieces": self.pieces_status,
                "voice": {"on": self.voice_mode, "heard": self.voice_heard, "error": self.voice_error,
                          "listening": bool(self._listener and not self._listener.error and self.voice_mode)},
                "voice_local": bool(self.real_arm is not None and self.speech),   # the server speaks; the app stays quiet
                "log": self.log[-80:],
            }


def make_handler(game: Game):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                data = json.loads(self.rfile.read(min(n, 65536)))
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/api/tts":
                text = (parse_qs(url.query).get("text") or [""])[0]
                audio = game.speech.wav(text) if game.speech else None
                if audio is None:
                    reason = game.speech.error if game.speech else "text-to-speech disabled"
                    return self._json(503, {"ok": False, "message": reason or "no text"})
                return self._send(200, audio, "audio/wav")
            if self.path == "/api/state":
                return self._json(200, game.snapshot())
            if url.path == "/api/calibration.jpg":
                from .auto_calibrate import REPO
                f = REPO / "captures" / "calibration.jpg"
                return self._send(200, f.read_bytes(), "image/jpeg") if f.exists() else self._json(404, {"error": "no photo yet"})
            if self.path == "/api/pgn":
                return self._send(200, game.pgn().encode(), "text/plain; charset=utf-8")
            self._json(404, {"error": "not found"})

        def do_POST(self):
            data = self._body()
            if self.path == "/api/move":
                ok, msg = game.human_move(str(data.get("text", "")), str(data.get("source", "dashboard")))
                return self._json(200 if ok else 400, {"ok": ok, "message": msg})
            if self.path == "/api/voice":
                ok, msg = game.set_voice(bool(data.get("on")))
                return self._json(200 if ok else 400, {"ok": ok, "message": msg})
            if self.path == "/api/say":
                ok, msg = game.say_move(str(data.get("text", "")))
                return self._json(200 if ok else 400, {"ok": ok, "message": msg})
            if self.path == "/api/new":
                game.new_game(data.get("skill"), data.get("fen"), data.get("human_color"))
                return self._json(200, {"ok": True, "message": "New game"})
            if self.path == "/api/pause":
                game.set_paused(bool(data.get("paused", True)))
                return self._json(200, {"ok": True})
            if self.path == "/api/handdone":
                ok, msg = game.finish_by_hand()
                return self._json(200 if ok else 400, {"ok": ok, "message": msg})
            if self.path == "/api/undo":
                ok, msg = game.undo()
                return self._json(200 if ok else 400, {"ok": ok, "message": msg})
            if self.path == "/api/resign":
                ok, msg = game.resign()
                return self._json(200 if ok else 400, {"ok": ok, "message": msg})
            if self.path == "/api/scan":
                ok, msg = game.scan_human_move()
                return self._json(200 if ok else 400, {"ok": ok, "message": msg})
            if self.path == "/api/calibrate":
                ok, body = game.calibrate_check(bool(data.get("apply")))
                return self._json(200 if ok else 400, {"ok": ok, **body})
            if self.path == "/api/hint":
                ok, res = game.get_hint()
                body = {"ok": ok, "hint": res, "message": f"Try {res['san']}"} if ok else {"ok": ok, "message": res}
                return self._json(200 if ok else 400, body)
            self._json(404, {"error": "not found"})

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--skill", type=int, default=10)
    ap.add_argument("--time", type=float, default=0.5)
    ap.add_argument("--stockfish", default=None)
    ap.add_argument("--board", default=str(DEFAULT_BOARD))
    ap.add_argument("--arm-step", type=float, default=0.12,
                    help="seconds per simulated arm motion step (0 = instant dry-run)")
    ap.add_argument("--voice", default=DEFAULT_VOICE, help="Piper voice name (file in --voice-dir)")
    ap.add_argument("--voice-dir", default=str(DEFAULT_VOICE_DIR))
    ap.add_argument("--real-arm", action="store_true",
                    help="drive the real TM5 (needs tm_driver, make camera, TMflow project running)")
    ap.add_argument("--arm-speed", type=float, default=30.0, help="real arm travel speed, percent")
    ap.add_argument("--no-auto-calibrate", action="store_true",
                    help="real arm: don't re-find the board and plates at start-up")
    ap.add_argument("--swap-check", action="store_true",
                    help="warn when pieces look swapped (off by default: it gave false alarms)")
    ap.add_argument("--fresh", action="store_true", help="ignore the saved game and start a new one")
    ap.add_argument("--no-tts", action="store_true", help="disable Piper; dashboard uses the browser voice")
    args = ap.parse_args()

    import socket
    # Fail BEFORE touching the arm if the port is taken: a half-started server with a live arm
    # connection once kept running and fought the real one.
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)     # same as the real server
        try:
            probe.bind((args.host, args.port))
        except OSError as e:
            raise SystemExit(f"port {args.port} is already in use ({e}): another server is running; nothing started")

    cfg = EngineConfig(path=args.stockfish, skill_level=args.skill,
                       think_time=args.time, random_fallback=True)
    geo = BoardGeometry.from_yaml(args.board) if Path(args.board).exists() else None
    speech = None if args.no_tts else Speech(args.voice_dir, args.voice)
    real_arm = None
    if args.real_arm:
        from .real_arm import RealArm
        real_arm = RealArm(geo, speed_pct=args.arm_speed)
        real_arm.home()                                  # wait at the photo pose
        if not args.no_auto_calibrate:                   # the board / plates may have moved since last time
            from . import auto_calibrate as ac
            from .take_photo import photo
            try:
                res = ac.analyse(photo(real_arm, real_arm.node), annotate=ac.REPO / "captures" / "calibration.jpg")
            except TimeoutError as e:                    # no picture: start anyway with the saved positions
                print(f"auto-calibration skipped: {e}")
                res = {"ok": True, "text": [], "plates": [], "skipped": True}
            print("\n".join(res["text"]))
            if res.get("skipped"):
                pass
            elif not res["ok"]:
                raise SystemExit(f"Auto-calibration failed: {res['error']}\n"
                                 f"Fix the view (or start with --no-auto-calibrate to use the saved positions).")
            if not res.get("skipped"):
                print("auto-calibration:", "; ".join(ac.apply(res)) or "board position saved")
                geo = BoardGeometry.from_yaml(ac.BOARD_YAML)
                real_arm.geo = geo
    state_path = None
    if real_arm is not None:
        state_path = Path(args.board).parent / "game_state.json"
        if args.fresh and state_path.exists():
            state_path.unlink()
    game = Game(cfg, geo, arm_step_s=args.arm_step, speech=speech, real_arm=real_arm, state_path=state_path)
    game.swap_check = args.swap_check
    print(f"RoboChess server on http://{args.host}:{args.port}  (engine: {game.game.engine_name})")
    if speech:
        print(f"  voice: {speech.name or 'unavailable — ' + speech.error}")
    ThreadingHTTPServer((args.host, args.port), make_handler(game)).serve_forever()


if __name__ == "__main__":
    main()
