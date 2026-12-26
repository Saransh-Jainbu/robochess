import json
import shutil
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / "ros2_ws" / "src" / "robochess"
sys.path.insert(0, str(PKG))

from robochess.core.board_geometry import BoardGeometry  # noqa: E402
from robochess.core.game import EngineConfig  # noqa: E402
from robochess.server import Game, make_handler  # noqa: E402

GEO = BoardGeometry(a1=(400, -108.5, 10), h1=(400, 108.5, 10), a8=(617, -108.5, 10),
                    graveyard=(500, -200, 10), reserve=(500, 200, 10))


def wait_phase(game: Game, phase: str, timeout: float = 10.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        s = game.snapshot()
        if s["phase"] == phase:
            return s
        time.sleep(0.02)
    raise AssertionError(f"phase never became {phase}: {game.snapshot()['phase']}")


@pytest.fixture
def game():
    g = Game(EngineConfig(think_time=0.05, random_fallback=True), GEO, arm_step_s=0.0)
    yield g
    g.game.close()


def test_move_robot_reply_and_history(game):
    ok, san = game.human_move("e4")
    assert ok and san == "e4"
    s = wait_phase(game, "human_turn")
    assert len(s["moves"]) == 2 and s["moves"][0] == "e4"
    assert len(s["fens"]) == 3 and s["fens"][0].startswith("rnbqkbnr/pppppppp")
    assert s["uci_moves"][0] == "e2e4"
    assert s["robot_say"].startswith("I ")
    assert s["action_index"] == len(s["actions"]) >= 1
    assert s["legal_moves"]


def test_illegal_and_wrong_turn(game):
    ok, msg = game.human_move("queen to h8")
    assert not ok and "legal" in msg
    game.set_paused(True)
    game.human_move("d4")
    assert game.snapshot()["phase"] == "paused"
    ok, msg = game.human_move("e4")
    assert not ok and "robot" in msg
    game.set_paused(False)
    wait_phase(game, "human_turn")


def test_undo_takes_back_full_move(game):
    game.human_move("e4")
    wait_phase(game, "human_turn")
    ok, _ = game.undo()
    assert ok
    s = game.snapshot()
    assert s["moves"] == [] and s["phase"] == "human_turn" and s["turn"] == "white"
    assert not game.undo()[0]


def test_resign_and_pgn(game):
    game.human_move("e4")
    wait_phase(game, "human_turn")
    ok, msg = game.resign()
    assert ok and game.snapshot()["phase"] == "game_over"
    assert not game.human_move("d4")[0]
    pgn = game.pgn()
    assert "1. e4" in pgn and '[Result "0-1"]' in pgn


def test_new_game_resets_and_clamps_skill(game):
    game.human_move("e4")
    wait_phase(game, "human_turn")
    gid = game.snapshot()["game_id"]
    game.new_game(99)
    s = game.snapshot()
    assert s["moves"] == [] and s["skill"] == 20 and s["game_id"] == gid + 1


def test_http_api_roundtrip(game):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(game))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(path, body=None):
        req = urllib.request.Request(base + path, data=json.dumps(body or {}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    try:
        assert post("/api/move", {"text": "knight to f3", "source": "voice"}) == (200, {"ok": True, "message": "Nf3"})
        assert post("/api/move", {"text": "nonsense"})[0] == 400
        wait_phase(game, "human_turn")
        with urllib.request.urlopen(base + "/api/state") as r:
            s = json.load(r)
        assert s["moves"][0] == "Nf3" and any(e["source"] == "voice" for e in s["log"])
        with urllib.request.urlopen(base + "/api/pgn") as r:
            assert "1. Nf3" in r.read().decode()
    finally:
        srv.shutdown()


HAVE_STOCKFISH = bool(shutil.which("stockfish") or shutil.which("stockfish", path="/usr/games"))


@pytest.mark.skipif(not HAVE_STOCKFISH, reason="stockfish not installed")
def test_hint_and_eval_with_stockfish():
    g = Game(EngineConfig(think_time=0.05), GEO, arm_step_s=0.0)
    try:
        ok, hint = g.get_hint()
        assert ok and hint["uci"] in g.snapshot()["legal_moves"]
        g.human_move(hint["uci"])
        s = wait_phase(g, "human_turn")
        assert s["eval"] is not None and ("cp" in s["eval"])
    finally:
        g.game.close()


# ---------------- Piper text-to-speech ----------------
from robochess.tts import Speech, speakable  # noqa: E402


def test_speakable_reads_squares_and_pieces():
    assert speakable("I play knight from g8 to f6.") == "I play knight from G 8 to F 6."
    assert speakable("Hint: Nf3") == "Hint: knight F 3"
    assert speakable("O-O-O then O-O") == "castles queenside then castles kingside"


def test_speech_missing_voice_degrades_gracefully(tmp_path):
    s = Speech(voice_dir=tmp_path, voice="nope")
    assert s.wav("hello") is None and not s.available and s.error


@pytest.mark.skipif(not Speech().available, reason="piper voice not installed")
def test_piper_wav_and_http_endpoint():
    g = Game(EngineConfig(think_time=0.05, random_fallback=True), GEO, speech=Speech())
    try:
        audio = g.speech.wav("I castle kingside.")
        assert audio[:4] == b"RIFF" and len(audio) > 10000
        assert g.snapshot()["tts"].startswith("Piper")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(g))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/api/tts?text=I%20play%20e4."
            with urllib.request.urlopen(url) as r:
                assert r.headers["Content-Type"] == "audio/wav" and r.read(4) == b"RIFF"
        finally:
            srv.shutdown()
    finally:
        g.game.close()
