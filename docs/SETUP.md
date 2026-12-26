# Week 1: Hardware bring-up

Work through these in order. Keep the E-stop within reach whenever the arm is powered.

## 0. Identify the arm

Confirmed: **TM5-900** (900 mm reach, 4 kg payload), recorded in
`config/board.yaml`. Controller runs **TMflow 1.88.2900** (shown under System > Update), which is
supported by the ROS 2 driver. The ROS driver needs **TMflow 1.80 or newer**.

## 1. Workstation software (once)

```bash
bash scripts/setup_ubuntu.sh
```
This installs ROS 2 Humble, MoveIt 2 and Stockfish, clones `tmr_ros2` (humble branch) into
`ros2_ws/src`, and builds the workspace.

## 2. Network: laptop ⇄ TM5 controller

1. Plug an ethernet cable from the laptop (`enp52s0`) into the controller's **LAN port** (not the GigE camera port).
2. In TMflow: **System > Network**. Note the robot IP, e.g. `<robot-ip>`, and put it in `config/board.yaml`.
3. Give the laptop a static IP on the same subnet. This does not affect Wi-Fi:
   ```bash
   nmcli con add type ethernet ifname enp52s0 con-name tm-robot \
         ipv4.method manual ipv4.addresses <laptop-ip>/24
   nmcli con up tm-robot
   ```

## 3. TMflow configuration for the ROS driver

1. **System > Setting > Connection > Ethernet Slave**: set the Data Table to include robot state and enable it (port 5891).
2. Create a project: *Start → Listen node*. Set the Listen node's *Send Message* to on. Save it, then press **Play**.
   The Listen node opens port 5890, which the driver uses to send motion scripts.
3. Check from the laptop:
   ```bash
   bash scripts/check_arm.sh <robot-ip>      # expect 4 × [OK]
   ```

## 4. Start the driver and look at the robot

```bash
ros2 launch robochess tm_driver.launch.py robot_ip:=<robot-ip>
# in another terminal:
ros2 topic echo /feedback_states --once      # joint positions → driver is talking to the arm
```

## 5. Gripper

Already mounted and tested: the gripper is driven by **End Module DO0**, where **ON closes it and
OFF opens it**. At rest, End_DI0 = 1 and End_AI0 ≈ 2.23 V (probably gripper feedback, not yet used).
To test it again from the laptop, with the driver running and `team_11_dont_delete` playing:
```bash
ros2 service call /set_io tm_msgs/srv/SetIO "{module: 1, type: 1, pin: 0, state: 1}"   # close
ros2 service call /set_io tm_msgs/srv/SetIO "{module: 1, type: 1, pin: 0, state: 0}"   # open
```

Set the TCP in TMflow to the **fingertip centre**, so all coordinates below refer to the gripper tip.

## 6. Board calibration

1. Fix the board to the table. It must not move after calibration.
2. In TMflow, hand-guide or jog the gripper tip to the centre of **a1**, almost touching the board.
   Read X, Y, Z in the **base** frame and enter them as `board.a1`.
3. Repeat for **h1** and **a8**.
4. Pick graveyard and reserve spots off the board, reachable and clear of the board.
5. Measure the gripper close height for each piece type and fill `grasp_height`.

### 6a. Automatic re-calibration (when the board has moved)

No measuring needed. The wrist camera photographs the board from the saved TMflow pose and the
board is located by OpenCV (corner lattice + folding seam, about 0.15 mm accuracy).

1. `make camera` (receiver first), start the tm_driver, press Play in TMflow so a fresh photo lands in `captures/latest.jpg`.
2. `cd ros2_ws/src/robochess && python3 -m robochess.auto_calibrate` shows the result and how far the board moved.
3. Add `--write` to update `config/board.yaml`, then check with `ros2 run robochess hover_test` (slow, E-stop in hand).

If it says the square size is off, the TMflow photo pose changed: re-teach it, then re-learn the mapping with
`--make-reference PHOTO` while board.yaml is known to be correct. Height (z) and grasp heights are not touched.

## 7. First motion: smoke test (hover only)

```bash
ros2 run robochess arm_smoke_test --ros-args -p board:=$PWD/ros2_ws/src/robochess/config/board.yaml
```
This runs at 10 % speed and asks for ENTER before every step. It opens and closes the gripper,
moves HOME, then hovers 120 mm above a1, h1, a8 and h8. **Check that each hover is over the right
square before ever running a real pick.** Adjust `home_joints` in `tm_arm.py` to a pose that suits
your table.

## Next steps (week 2 and later)

- Vision: publish a 64-square colour/occupancy map, then `detect_move()` → `POST /api/move {"source":"camera"}`
- Voice: Vosk text → `POST /api/move {"source":"voice"}`; read `robot_say` from `/api/state` → Piper TTS
- Robotics: swap `DryRunArm` for `TMArm` in `server.py` once the smoke test passes
