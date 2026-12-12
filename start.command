#!/bin/bash
# Double-click in Finder (macOS) to start the web interface.
# The first run creates .venv and installs the app. Close the window or press Ctrl+C to stop.
cd "$(dirname "$0")" || exit 1
set -e

URL="http://127.0.0.1:8765/"

if [ ! -x .venv/bin/ble-thermal-printer ]; then
  echo "First run: installing into .venv ..."
  python3 -m venv .venv
  .venv/bin/pip install -q -e .
fi

# Already running (e.g. in another window): just open the page.
if curl -fs -o /dev/null --max-time 2 "$URL"; then
  echo "Already running; opening $URL"
  open "$URL"
  exit 0
fi

exec .venv/bin/ble-thermal-printer serve
