# RoboChess

Vision-guided autonomous chess player on a Techman TM5 arm.
Intelligent Robot and Automation Lab, NTU.

```
human move ─┐                       ┌─> TM5 pick/place ─> physical board
(camera)    ├─> python-chess ─> Stockfish ─> move planner
voice  ─────┘      (legal?)                └─> TTS "I play e7 to e5"
```

## Layout

```
robochess/
├── ros2_ws/src/robochess/        ROS 2 (ament_python) package
│   ├── robochess/core/           hardware-independent logic (no ROS imports)
│   │   ├── game.py               board state + Stockfish (moves, eval, hints)  (AI / chess)
│   │   ├── move_detection.py     camera occupancy -> legal move                (vision)
│   │   ├── voice_parser.py       "knight to f3" -> Nf3                         (voice)
│   │   ├── move_planner.py       chess move -> pick/place actions              (robotics)
│   │   ├── board_geometry.py     square -> robot XYZ from calibration          (robotics)
│   │   └── arm.py                Arm interface + DryRunArm
│   ├── robochess/server.py       game server + JSON API for the dashboard
│   ├── robochess/tm_arm.py       real TM5 backend (tm_driver, TMscript)
│   ├── robochess/tm_camera_server.py  receives wrist-camera frames from TMvision
│   ├── robochess/tts.py          robot voice (Piper neural TTS)
│   ├── robochess/vision_node.py  live camera → automatic move detection (port 8770)
│   ├── robochess/vision/         board warp, change scores, motion gate, simulated camera
│   ├── robochess/{wrist_test,arm_smoke_test,calibrate_board,read_tip}.py  bring-up tools
│   ├── config/board.yaml         board calibration, robot IP, TCP, engine settings
│   └── launch/tm_driver.launch.py
├── dashboard/                    Go laptop app (single binary, web UI embedded)
│   ├── main.go                   flags + wiring
│   ├── hub.go                    Server-Sent Events fan-out to browsers
│   ├── backend.go                proxy + live state from the game server
│   ├── telemetry.go              TM5 Ethernet Slave client (port 5891) + simulator
│   ├── camera.go                 serves the newest wrist-camera frame
│   ├── supervisor.go             desktop app: starts/stops the Python game server
│   ├── window_app.go             native window (WebKitGTK, built with -tags app)
│   ├── vision.go                 proxy + live status for the vision node
│   └── web/                      UI: index.html, app.css, app.js, pieces.js
├── scripts/
│   ├── setup_ubuntu.sh           ROS 2 Humble, MoveIt 2, Stockfish, TM driver (needs sudo)
│   ├── check_arm.sh              network + TMflow port check
│   └── fake_tm_slave.py          fake robot telemetry stream for developing without the arm
├── tests/                        pytest, runs without ROS or hardware
└── docs/                         SETUP.md (bring-up), PROGRESS.md (log + next steps)
```

## Desktop app

```bash
make install-app     # builds the app and adds "RoboChess" to the Ubuntu app grid (no sudo)
```

Click **RoboChess** in the app grid (or pin it to the dock). It opens in its own window, starts the
game server (Stockfish + the Piper voice) automatically, and stops it when you close the window.
Right-click the icon for **Start with simulated arm** or **Open in web browser instead**.
Phones and other laptops can still open `http://<laptop>:8088` if the app is started with `-listen 0.0.0.0:8088`.

The robot's voice is [Piper](https://github.com/OHF-Voice/piper1-gpl), a free, offline neural TTS engine
(voice `en_US-lessac-medium`, downloaded by `scripts/setup_ubuntu.sh` into `voices/`). Without it the app
falls back to the browser's voice.

## Automatic move detection (camera)

Play on the real board, with no buttons: a fixed overhead camera watches the board, waits until your
hand has left (about 1 s without motion), works out which squares changed, and matches that against the
legal moves (captures, castling, en passant and promotion included). The move then appears in the app.
After the robot moves, the camera checks that the piece landed where it should.

```bash
./dashboard/robochess -robot sim -camera sim         # simulation: virtual hand + arm, no hardware
./dashboard/robochess -robot <robot-ip> -camera 2  # lab: overhead USB camera / Gemini 2 at /dev/video2
CAMERA=2 make install-app                            # make the launcher start the camera too
```

First time with a real camera: open **Camera → Live board camera** and click the 4 outer corners of the
board (a1, h1, h8, a8). They are saved in `config/vision.yaml`. **Re-sync board** tells the camera
"the board is correct now" after fixing anything by hand.

Tested on the simulated camera: 480/480 random moves, plus special moves, a hand left over the board
(never treated as a move) and ±10 % lighting changes. A real camera still needs testing in the lab,
especially for glare and shadows.

## Quick start (no robot needed)

```bash
make test test-go          # Python + Go tests
make server                # terminal 1: game server on :8765 (simulated arm)
make dashboard ROBOT=sim   # terminal 2: dashboard on http://localhost:8088
```

In the lab, use `make dashboard ROBOT=<robot-ip>` for live arm telemetry. To try the real
telemetry code path without the arm, run `python3 scripts/fake_tm_slave.py` and then
`make dashboard ROBOT=127.0.0.1`.

## Dashboard


A Go app (standard library only) that serves the UI, proxies `/api/*` to the Python game server,
and pushes live updates to every open browser over Server-Sent Events (`/events`).

**Play**
- drag-and-drop or click-to-move with legal-move dots, smooth piece animation, promotion picker
- type or say moves: `e4`, `Nf3`, `knight to f3`, `castle kingside` (the mic button uses the browser's speech
  recognition, so it appears in Chrome/Edge)
- engine evaluation bar, hint arrow, takeback, resign, flip board, captured pieces with material count
- move list with full history replay (←/→, Home/End), copy or download PGN

**Watch the robot**
- **Perceive → Decide → Act** status, the robot's sentence, and each pick/place step as the arm executes it,
  with the squares it's working on glowing on the board
- **Arm tab:** live TM5 telemetry read straight from the robot (link, mode, speed, project, E-stop, errors,
  gripper and end-effector I/O, joint angles, fingertip pose, frame rate). It's clearly labelled when simulated.
- **Camera tab:** newest wrist-camera frame from `tm_camera_server`, click to enlarge
- **Log tab:** every event (you, voice, camera, robot, arm, system) with filters

**Comfort:** dark and light themes, move sounds, optional spoken announcements, keyboard shortcuts
(`/` type a move · `h` hint · `u` takeback · `f` flip · `s` sound), and it works on a phone-width screen.


Dashboard flags: `-listen 127.0.0.1:8088 -backend http://127.0.0.1:8765 -robot <ip|sim> -captures ../captures -open -dev`
(`-dev` serves `web/` from disk, so UI edits show up on refresh without rebuilding).

### Game server API

| Method | Path | Body | |
|---|---|---|---|
| GET  | `/api/state`  | | full snapshot: FEN, squares, phase, moves, FEN history, eval, actions, log, ... |
| GET  | `/api/pgn`    | | PGN of the current game |
| POST | `/api/move`   | `{"text": "knight to f3", "source": "voice"}` | human move from any input |
| POST | `/api/new`    | `{"skill": 0-20}` | new game |
| POST | `/api/undo`   | | take back the last full move |
| POST | `/api/hint`   | | engine suggestion for the human |
| POST | `/api/resign` | | human resigns |
| POST | `/api/pause`  | `{"paused": true}` | pause / resume the robot |
| GET  | `/api/tts?text=…` | | robot voice as WAV (Piper); 503 if unavailable |

The camera and voice nodes should post to `/api/move` with their own `source`, so the dashboard shows every
input in one log. `python3 -m robochess.server --arm-step 0.12` sets how long each simulated arm motion takes
(`0` = instant).

## Hardware

See [docs/SETUP.md](docs/SETUP.md).
