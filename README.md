<div align="center">

# ♞ RoboChess

**A robot arm that plays chess with you on a real board, by hand or by voice.**

Techman TM5-900 · ROS 2 Humble · OpenCV · Stockfish · Go
<br>Intelligent Robot and Automation Lab, National Taiwan University

[**▶ Watch the demo**](https://youtu.be/Ko17N9ukJVM) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Running the real arm](#running-the-real-arm)

[![Watch the demo video](docs/media/demo.jpg)](https://youtu.be/Ko17N9ukJVM)

</div>

## In action

![The arm playing its move, at 3x speed](docs/media/arm.gif)

You move a piece on an ordinary board: no sensors, no markers. The camera on the robot's wrist sees the
move, Stockfish picks a reply, and the arm plays it, captures included.

## Features

- **Plays on a real board.** One wrist camera finds the board, all 64 squares and both capture plates.
- **Detects your move by itself** and accepts it only if it is legal; otherwise it asks you to put the pieces back.
- **Voice mode.** Say *"pawn e2 to e4"* and the arm makes your move, then answers with its own. Speech
  recognition runs offline.
- **Collision-aware picking.** Before every pick it chooses a wrist angle and grip height that clear the neighbours.
- **Talks** with an offline neural voice (Piper).
- **Desktop app** showing the game, the robot's current step, live arm telemetry, the camera and an event log.
- **Recovers from trouble:** pause, resume, "Done by hand" for a move the arm cannot make, one-click re-calibration,
  and the game is saved across restarts.
- **Runs without a robot**, with a simulated arm.

## Desktop app

![The desktop app during a simulated game](docs/media/app.png)

## How it works

```mermaid
flowchart LR
    H([Your move<br>hand or voice]) --> V[Perceive<br>wrist camera + OpenCV<br>Whisper]
    V --> R{Legal?<br>python-chess}
    R -- no --> W([Warn and wait])
    R -- yes --> S[Decide<br>Stockfish]
    S --> P[Plan<br>grasp planner]
    P --> A[Act<br>TM5-900 via ROS 2]
    A --> B([Real board])
```

### Seeing the board

![Calibration photo with detected square centres and plates](docs/media/calibration.jpg)

The board is located from its corner lattice and mapped with a homography (green dots are the computed square
centres, yellow circles the capture plates). Each square is then classified as empty, white or black with
classical image processing. Which piece is where comes from the game state, so no piece-recognition model is needed.

### Not knocking pieces over

![The grasp planner turning the wrist to clear a queen](docs/media/grasp.gif)

The gripper is wider than the gap between some pieces. The planner models the fingers, screws and neighbouring
pieces, then turns the wrist or raises the grip until the pick is clear.

### Measured

| | |
|---|---|
| Square occupancy, 93 saved photos | 99.26 % of 5,952 squares correct |
| Picks the planner refused as unsafe | 2.9 % of 11,969 evaluated |

Most occupancy errors came from a single photo where the board fit failed.

## Quick start

No robot needed. Requires Python 3.10, Go 1.18+ and Stockfish.

```bash
sudo apt install stockfish
pip install chess pytest numpy opencv-python pyyaml piper-tts
make test test-go          # Python and Go tests
make server                # terminal 1: game server, simulated arm
make dashboard ROBOT=sim   # terminal 2: app at http://localhost:8088
```

## Running the real arm

> ⚠️ The arm moves. Keep the E-stop in your hand, start slowly, and check hover positions before the first pick.

1. **Workstation (once):** `bash scripts/setup_ubuntu.sh` installs ROS 2 Humble, the Techman driver and the
   robot voice. For voice mode, also run:
   ```bash
   pip install faster-whisper
   python3 -c "from faster_whisper import download_model; download_model('small.en', output_dir='models/faster-whisper-small.en')"
   ```
2. **Robot:** follow [docs/SETUP.md](docs/SETUP.md). The TMflow project loops a *Vision* node (sends the wrist
   photo to the laptop, port 6189) and a *Listen* node (receives motion commands).
3. **Start:** press Play in TMflow, then
   ```bash
   make app                                  # needs the GTK 3 and WebKitGTK development packages
   cd dashboard && ./robochess -robot <robot-ip>
   ```
   The app starts the ROS driver, camera receiver and game server, and stops them when you close it.
   The arm runs at 30 % speed by default; change it with `-server-args "--arm-speed 20"`.

`make install-app` (with `ROBOT_IP=<robot-ip>`) adds RoboChess to the Ubuntu app grid.

## Project layout

```
ros2_ws/src/robochess/     ROS 2 package
  robochess/core/          chess logic, move detection, voice parsing, grasp planning (no ROS needed)
  robochess/vision/        board finding and square occupancy
  robochess/server.py      game server and JSON API
  robochess/tm_arm.py      TM5 motion backend
  config/                  board calibration and camera photo pose
dashboard/                 Go desktop app with an embedded web UI
tests/                     pytest suite, runs without ROS or hardware
tools/                     experimental piece-classifier training (not used in play)
scripts/                   setup, arm check, launcher install
```

The board geometry, photo pose and gripper model in this repository describe our own lab setup.
Recalibrate them for yours.

## License

[Apache 2.0](LICENSE)
