#!/usr/bin/env bash
# Build the RoboChess desktop app and add it to the Ubuntu app launcher (current user only, no sudo).
#   bash scripts/install_app.sh                 # no robot
#   ROBOT_IP=<robot-ip> bash scripts/install_app.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ROBOT_IP="${ROBOT_IP:-}"
CAMERA="${CAMERA:-}"     # overhead camera for automatic move detection, e.g. CAMERA=2 (/dev/video2)
BIN="$ROOT/dashboard/robochess"

echo "==> Building the app (native window, WebKitGTK)"
(cd "$ROOT/dashboard" && go build -tags app -o robochess .)

echo "==> Installing icon and launcher"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
APP_DIR="$HOME/.local/share/applications"
mkdir -p "$ICON_DIR" "$APP_DIR"
cp "$ROOT/dashboard/assets/robochess.svg" "$ICON_DIR/robochess.svg"

cat > "$APP_DIR/robochess.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Version=1.0
Name=RoboChess
GenericName=Robot chess
Comment=Play chess against the TM5-900 robot arm
Exec="$BIN" -robot $ROBOT_IP${CAMERA:+ -camera $CAMERA}
Icon=robochess
Terminal=false
Categories=Game;BoardGame;
Keywords=chess;robot;stockfish;tm5;
StartupWMClass=robochess
Actions=simulated;browser;

[Desktop Action simulated]
Name=Simulation (no robot, simulated camera)
Exec="$BIN" -robot sim -camera sim

[Desktop Action browser]
Name=Open in web browser instead
Exec="$BIN" -robot $ROBOT_IP -window=false -open
DESKTOP
chmod 644 "$APP_DIR/robochess.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database "$APP_DIR" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo
echo "Installed. Find \"RoboChess\" in the app grid (press Super, type robochess) and pin it to the dock."
echo "Right-click the icon for: Simulation (no robot, simulated camera) / Open in web browser."
echo "Robot IP: $ROBOT_IP   camera: ${CAMERA:-none}   (re-run with ROBOT_IP=... CAMERA=... to change)"
