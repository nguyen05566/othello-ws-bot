#!/usr/bin/env bash
# Chạy chủ bàn + 15 guest trong tmux. Đổi số guest: SLOTS=20 ./run_fleet.sh
set -e
cd "$(dirname "$0")"
export OWNER_LOG="${OWNER_LOG:-/tmp/othello.log}"
SLOTS="${SLOTS:-15}"
BET="${BET:-8}"

command -v tmux >/dev/null || { echo "cần tmux: sudo apt install -y tmux"; exit 1; }

tmux kill-session -t othello 2>/dev/null || true
tmux kill-session -t fleet 2>/dev/null || true
sleep 2

tmux new-session -d -s othello -c "$PWD/bot" \
  "python3 othello_bot.py --bet $BET --recreate > $OWNER_LOG 2>&1"
sleep 8
tmux new-session -d -s fleet -c "$PWD/bot" \
  "python3 -u fleet.py --slots $SLOTS --owner-log $OWNER_LOG > /tmp/fleet.log 2>&1"

echo "owner: tmux othello  (log $OWNER_LOG)"
echo "fleet: tmux fleet    (log /tmp/fleet.log, $SLOTS slot)"
tmux ls
