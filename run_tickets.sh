#!/bin/bash
# Keeps tickets.py running all night:
#   - restarts it automatically if it crashes or is killed
#   - keeps the Mac awake (no sleep) while this is running
#   - stops only when tickets.py finishes normally (show times passed) or you press Ctrl+C
#   - seat picking: run `python3 tickets.py --login` once first (sign in to District with OTP)
#
# Usage (from the folder with tickets.py):
#   bash run_tickets.sh                      # same options as tickets.py, e.g.
#   bash run_tickets.sh --date 2026-12-17,2026-12-19,2026-12-20

cd "$(dirname "$0")" || exit 1
LOG="tickets_restarts.log"

# Keep the Mac awake for as long as this launcher runs (lid must stay open).
if command -v caffeinate >/dev/null 2>&1; then
  caffeinate -dims -w $$ &
fi

trap 'echo; echo "Stopped by you."; exit 0' INT TERM

while true; do
  # Close a Firefox left over from a crashed run (it would lock the seat-picking profile).
  pkill -f "district_firefox_profile" 2>/dev/null && sleep 2
  python3 -u tickets.py "$@"
  code=$?
  if [ "$code" -eq 0 ]; then
    echo "tickets.py finished normally. Bye."
    break
  fi
  echo "$(date '+%Y-%m-%d %H:%M:%S') tickets.py stopped with code $code; restarting in 10s" | tee -a "$LOG"
  sleep 10
done
