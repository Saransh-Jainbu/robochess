#!/usr/bin/env bash
# Check the PC can reach the TM5 controller and its two driver ports.
#   bash scripts/check_arm.sh ROBOT_IP
IP="${1:?usage: check_arm.sh ROBOT_IP}"
ok(){ echo "  [OK]   $*"; }; bad(){ echo "  [FAIL] $*"; }

echo "TM5 connectivity check -> $IP"
ip -4 route get "$IP" >/dev/null 2>&1 && ok "route: $(ip -4 route get "$IP" | head -1)" \
  || bad "no route to $IP — set a static IP on the ethernet port (docs/SETUP.md §2)"

ping -c 2 -W 1 "$IP" >/dev/null 2>&1 && ok "ping" \
  || bad "ping — cable? robot powered? same subnet?"

nc -z -w 2 "$IP" 5891 && ok "port 5891 (Ethernet Slave / status)" \
  || bad "port 5891 — enable Ethernet Slave in TMflow: System > Setting > Connection"

nc -z -w 2 "$IP" 5890 && ok "port 5890 (Listen node / scripts)" \
  || bad "port 5890 — run a TMflow project with a Listen node (and press Play)"
