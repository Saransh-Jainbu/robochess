# Quick commands (no ROS required for test/play)
PKG := ros2_ws/src/robochess

test:
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest -q tests

play:
	cd $(PKG) && python3 -m robochess.cli

check-arm:
	bash scripts/check_arm.sh $(IP)

build:
	cd ros2_ws && . /opt/ros/humble/setup.sh && colcon build --symlink-install

.PHONY: test play check-arm build

# Laptop dashboard: run `make server` and `make dashboard` in two terminals,
# then open http://localhost:8088
#   make dashboard ROBOT=<robot-ip>   # live arm telemetry (in the lab)
#   make dashboard ROBOT=sim            # simulated telemetry (anywhere)
ROBOT ?=
server:
	cd $(PKG) && PATH="$$PATH:/usr/games" python3 -m robochess.server

# Game server driving the REAL arm (arm moves! E-stop in hand). Needs tm_driver, `make camera`, TMflow project playing.
server-real:
	bash -c 'source /opt/ros/humble/setup.bash && source ros2_ws/install/setup.bash && cd $(PKG) && PATH="$$PATH:/usr/games" python3 -m robochess.server --real-arm'

dashboard:
	cd dashboard && go run . -open -robot "$(ROBOT)"

# Desktop app: native window that also starts/stops the game server
app:
	cd dashboard && go build -tags app -o robochess .

install-app:
	bash scripts/install_app.sh

camera:
	cd $(PKG) && python3 -m robochess.tm_camera_server

test-go:
	cd dashboard && go vet ./... && go test ./...

.PHONY: server server-real dashboard camera test-go app install-app
