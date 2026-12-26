#!/usr/bin/env bash
# One-time workstation setup for RoboChess on Ubuntu 22.04 (needs sudo).
#   bash scripts/setup_ubuntu.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WS="$ROOT/ros2_ws"

echo "==> 1/5 ROS 2 Humble apt repo"
if [ -e /etc/apt/sources.list.d/ros2.sources ] && [ -f /etc/apt/sources.list.d/ros2.list ]; then
  # Official ros2-apt-source package already configures the repo; a second
  # ros2.list entry with a different Signed-By makes apt refuse to run.
  echo "    removing duplicate ros2.list (ros2-apt-source package already provides ros2.sources)"
  sudo rm /etc/apt/sources.list.d/ros2.list
fi
if [ ! -e /etc/apt/sources.list.d/ros2.sources ] && [ ! -f /etc/apt/sources.list.d/ros2.list ]; then
  sudo apt update && sudo apt install -y software-properties-common curl
  sudo add-apt-repository -y universe
  sudo curl -sSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key \
       -o /usr/share/keyrings/ros-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] \
http://packages.ros.org/ros2/ubuntu $(. /etc/os-release && echo $UBUNTU_CODENAME) main" \
    | sudo tee /etc/apt/sources.list.d/ros2.list >/dev/null
fi

echo "==> 2/5 ROS 2 Humble + MoveIt 2 + tools"
sudo apt update
sudo apt install -y ros-humble-desktop ros-humble-moveit \
  ros-humble-ros2-control ros-humble-ros2-controllers \
  python3-colcon-common-extensions python3-rosdep python3-vcstool \
  python3-opencv python3-yaml python3-pip \
  stockfish netcat-openbsd

echo "==> 3/5 Python packages + Piper voice"
pip3 install --user chess piper-tts
VOICES="$ROOT/voices"
if [ ! -f "$VOICES/en_US-lessac-medium.onnx" ]; then
  mkdir -p "$VOICES"
  python3 -m piper.download_voices --download-dir "$VOICES" en_US-lessac-medium
fi

echo "==> 4/5 Techman TM ROS 2 driver (humble branch)"
mkdir -p "$WS/src"
if [ ! -d "$WS/src/tmr_ros2" ]; then
  git clone -b humble https://github.com/TechmanRobotInc/tmr_ros2.git "$WS/src/tmr_ros2"
fi

echo "==> 5/5 rosdep + build"
# ROS setup files reference unset variables, so relax `set -u` while sourcing.
set +u
# shellcheck disable=SC1091
source /opt/ros/humble/setup.bash
set -u
[ -f /etc/ros/rosdep/sources.list.d/20-default.list ] || sudo rosdep init
rosdep update
cd "$WS"
rosdep install --from-paths src --ignore-src -r -y
colcon build --symlink-install

grep -q "ros/humble/setup.bash" ~/.bashrc || echo "source /opt/ros/humble/setup.bash" >> ~/.bashrc
grep -q "$WS/install/setup.bash" ~/.bashrc || echo "source \"$WS/install/setup.bash\"" >> ~/.bashrc
echo
echo "Done. Open a new terminal, then:  ros2 pkg list | grep -E 'tm_driver|robochess'"
