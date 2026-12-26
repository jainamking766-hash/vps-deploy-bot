#!/usr/bin/env bash
# Usage: sudo bash install.sh            (menu)
#        sudo bash install.sh TOKEN ADMIN_ID
set -u
cd "$(dirname "$(readlink -f "$0")")"
DIR="$PWD"; SVC=crynodes-bot
[ "$EUID" -eq 0 ] || { echo "Run with sudo."; exit 1; }

deps() {
  apt-get update && apt-get install -y python3-venv python3-pip || return 1
  command -v docker >/dev/null || apt-get install -y docker.io || return 1
  systemctl enable --now docker
  python3 -m venv venv && venv/bin/pip install -r requirements.txt || return 1
  cat > /etc/systemd/system/$SVC.service <<UNIT
[Unit]
Description=CryNodes Discord bot
After=network-online.target docker.service
[Service]
WorkingDirectory=$DIR
ExecStart="$DIR/venv/bin/python" bot.py
Restart=on-failure
RestartSec=5
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
}
save() {
  [[ "$2" =~ ^[0-9]+$ ]] || { echo "Admin ID must be numbers."; return 1; }
  (umask 077; printf 'DISCORD_TOKEN=%s\nADMIN_ID=%s\n' "$1" "$2" > .env)
  echo "Saved."
}
config() { read -rsp "Bot token: " T; echo; read -rp "Your Discord user ID: " A; save "$T" "$A"; }
start() { systemctl enable $SVC && systemctl restart $SVC && echo "Bot started."; }

if [ $# -eq 2 ]; then deps && save "$1" "$2" && start; exit; fi

while true; do
  printf '\n\033[1;36m=== CryNodes VPS Bot ===\033[0m\n'
  echo "1) Install   2) Set token   3) Start/Restart   4) Stop"
  echo "5) Logs      6) Status      7) Uninstall       0) Exit"
  read -rp "Choose: " c || exit
  case $c in
    1) deps && config && start ;;
    2) config ;;
    3) start ;;
    4) systemctl stop $SVC ;;
    5) journalctl -u $SVC -n 50 --no-pager ;;
    6) systemctl status $SVC --no-pager ;;
    7) systemctl disable --now $SVC; rm -f /etc/systemd/system/$SVC.service; systemctl daemon-reload
       echo "Service removed. VPS containers were kept." ;;
    0) exit ;;
  esac
done
