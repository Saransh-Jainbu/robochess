import chess

from robochess.core.arm import DryRunArm
from robochess.core.board_geometry import BoardGeometry
from robochess.core.game import EngineConfig
from robochess.server import Game
from pathlib import Path

YAML = Path(__file__).resolve().parents[1] / "ros2_ws" / "src" / "robochess" / "config" / "board.yaml"


class FakeCameraArm(DryRunArm):
    """Stands in for RealArm: scan() 'photographs' a board we control."""
    def __init__(self, geo):
        super().__init__(geo, verbose=False)
        self.seen = chess.Board()

    def scan(self, expected=None):
        return {sq: (None if self.seen.piece_at(sq) is None else "w" if self.seen.piece_at(sq).color else "b")
                for sq in chess.SQUARES}


def make():
    arm = FakeCameraArm(BoardGeometry.from_yaml(YAML))
    g = Game(EngineConfig(think_time=0.05, skill_level=0, random_fallback=True), arm.geo, real_arm=arm)
    return g, arm


def test_scan_plays_the_human_move_seen_by_the_camera():
    g, arm = make()
    ok, msg = g.scan_human_move()                    # nothing moved yet
    assert not ok and "don't see" in msg
    arm.seen.push_uci("e2e4")
    ok, msg = g.scan_human_move()
    assert ok and msg == "e4"
    g.game.close()


def test_scan_rejects_an_illegal_picture():
    g, arm = make()
    arm.seen.remove_piece_at(chess.E2)               # a pawn vanished without going anywhere
    ok, msg = g.scan_human_move()
    assert not ok and "legal" in msg
    g.game.close()


def test_snapshot_works_for_a_game_that_started_from_a_fen():
    g, arm = make()
    g.new_game(0, "rnb1kb1r/pp2pppp/1qp2n2/3p2N1/3P1B2/8/PPP1PPPP/RN1QKB1R w KQkq - 4 5")
    ok, msg = g.human_move("g5h7")
    assert ok
    snap = g.snapshot()                        # used to raise: it replayed the moves from the standard start
    assert snap["moves"] == ["Nxh7"] and snap["fen"].startswith("rnb1kb1r/pp2ppp")
    g.game.close()


def _wait_quiet(g):
    import time
    for _ in range(200):
        if not g._say_running and not g._say_queue:
            return
        time.sleep(0.01)


def test_illegal_picture_is_spoken_but_never_twice_at_once(monkeypatch):
    import threading, time
    import robochess.server as srv
    said, now, peak = [], [0], [0]
    lock = threading.Lock()

    def slow_play(speech, text):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(0.05)
        said.append(text)
        with lock:
            now[0] -= 1
    monkeypatch.setattr(srv, "play_locally", slow_play)
    g, arm = make()
    g.speech = object()                                         # any truthy speech object: playback is mocked
    arm.seen.remove_piece_at(chess.E2)                          # a pawn vanished: no legal move explains it
    for _ in range(5):
        ok, _msg = g.scan_human_move()
        assert not ok
    _wait_quiet(g)
    assert said and all("legal" in t for t in said)
    assert peak[0] == 1                                         # one voice at a time, never overlapping
    g.game.close()


def test_speech_messages_play_in_order_one_after_another(monkeypatch):
    import time
    import robochess.server as srv
    order = []
    monkeypatch.setattr(srv, "play_locally", lambda speech, text: (time.sleep(0.03), order.append(text)))
    g, _arm = make()
    g.speech = object()
    for t in ("one", "two", "three"):
        g._say(t)
    _wait_quiet(g)
    assert order == ["one", "two", "three"]
    g.game.close()


def test_illegal_picture_raises_an_alert_for_the_app_and_a_legal_move_clears_it(monkeypatch):
    import robochess.server as srv
    monkeypatch.setattr(srv, "play_locally", lambda speech, text: None)
    g, arm = make()
    arm.seen.remove_piece_at(chess.E2)
    g.scan_human_move()
    alert = g.snapshot()["alert"]
    assert alert and "legal" in alert["text"] and alert["squares"] == ["e2"]
    g.game.close()


def test_game_is_saved_and_restored(tmp_path):
    arm = FakeCameraArm(BoardGeometry.from_yaml(YAML))
    cfg = EngineConfig(think_time=0.05, skill_level=0, random_fallback=True)
    path = tmp_path / "game_state.json"
    g = Game(cfg, arm.geo, real_arm=arm, state_path=path)
    g.game.board.push_uci("e2e4")
    g.game.board.push_uci("e7e5")
    g._autosave()
    fen = g.game.board.fen()
    g.game.close()
    g2 = Game(cfg, arm.geo, real_arm=arm, state_path=path)         # "server restart"
    assert g2.game.board.fen() == fen
    assert g2.game.board.root().fen() == chess.Board().fen()
    g2.game.close()


def test_restore_waits_for_the_human_check_when_robot_is_to_move(tmp_path):
    arm = FakeCameraArm(BoardGeometry.from_yaml(YAML))
    cfg = EngineConfig(think_time=0.05, skill_level=0, random_fallback=True)
    path = tmp_path / "game_state.json"
    g = Game(cfg, arm.geo, real_arm=arm, state_path=path)
    g.game.board.push_uci("e2e4")                  # robot (Black) to move
    g._autosave()
    g.game.close()
    g2 = Game(cfg, arm.geo, real_arm=arm, state_path=path)
    assert g2.paused and g2.phase == "paused"
    g2.game.close()


def test_human_can_play_black_and_the_robot_opens(tmp_path):
    import time
    arm = FakeCameraArm(BoardGeometry.from_yaml(YAML))
    cfg = EngineConfig(think_time=0.05, skill_level=0, random_fallback=True)
    g = Game(cfg, arm.geo, real_arm=arm, state_path=tmp_path / "s.json")
    g.new_game(None, None, "black")
    for _ in range(100):                          # the robot plays White's first move on its own
        with g.lock:
            if g.game.board.move_stack and g.phase == "human_turn":
                break
        time.sleep(0.1)
    assert g.game.robot_color == chess.WHITE
    assert len(g.game.board.move_stack) == 1 and g.game.board.turn == chess.BLACK
    assert g.snapshot()["human_color"] == "black"
    g.game.close()


def test_voice_mode_arm_plays_the_spoken_move_then_the_robot_answers(tmp_path):
    import time
    arm = FakeCameraArm(BoardGeometry.from_yaml(YAML))
    cfg = EngineConfig(think_time=0.05, skill_level=0, random_fallback=True)
    g = Game(cfg, arm.geo, real_arm=arm, state_path=tmp_path / "s.json")
    g.voice_mode = True
    ok, san = g.say_move("pawn e two to e four")
    assert ok and san == "e4"
    for _ in range(100):                          # the human's move, then the robot's reply
        with g.lock:
            if len(g.game.board.move_stack) == 2 and g.phase == "human_turn":
                break
        time.sleep(0.1)
    assert [m.uci() for m in g.game.board.move_stack][0] == "e2e4" and len(g.game.board.move_stack) == 2
    ok, msg = g.say_move("knight to e five")            # illegal: nothing moves
    assert not ok and len(g.game.board.move_stack) == 2
    g.game.close()


def test_a_stopped_robot_move_can_be_finished_by_hand():
    import time
    g, arm = make()

    def refuse(*a, **k):
        raise RuntimeError("no wrist angle clears the neighbours")
    arm.pick = refuse                                  # the arm gives up on the robot's move
    arm.seen.push_uci("e2e4")
    ok, _ = g.scan_human_move()
    assert ok
    for _ in range(100):                               # engine answers, arm refuses -> paused
        if g.phase == "paused":
            break
        time.sleep(0.1)
    assert g.phase == "paused" and g.can_finish_by_hand()
    before = len(g.game.board.move_stack)
    ok, _ = g.finish_by_hand()
    assert ok and len(g.game.board.move_stack) == before + 1
    assert g.phase == "human_turn" and not g.paused and not g.can_finish_by_hand()
    assert g.finish_by_hand()[0] is False              # nothing left to finish
    g.game.close()


def test_done_by_hand_still_works_after_a_server_restart(tmp_path):
    import json
    arm = FakeCameraArm(BoardGeometry.from_yaml(YAML))
    cfg = EngineConfig(think_time=0.05, skill_level=0, random_fallback=True)
    path = tmp_path / "game_state.json"
    g = Game(cfg, arm.geo, real_arm=arm, state_path=path)
    g.game.board.push_uci("e2e4")                          # black to move: the robot's turn
    g._autosave()
    g.game.close()
    d = json.loads(path.read_text())
    d["pending"] = ["robot", "e7e5"]                       # the arm had stopped on this move
    path.write_text(json.dumps(d))
    g2 = Game(cfg, arm.geo, real_arm=arm, state_path=path)
    assert g2.phase == "paused" and g2.can_finish_by_hand()
    assert g2.finish_by_hand()[0]
    assert g2.game.board.move_stack[-1].uci() == "e7e5"
    g2.game.close()
