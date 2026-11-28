#!/usr/bin/env bash
# Desktop launcher for owl_agent.py (multi-step GUI-Owl agent)
cd "$(dirname "$0")" || exit 1
source ${OWL_VENV:-.venv}/bin/activate
if ! curl -sf localhost:8081/v1/models >/dev/null; then
  echo "The GUI-Owl server is not running. Double-click GUI Owl Server first, then open this again."
  read -p "Press Enter to close..."
  exit 1
fi
echo "GUI Owl Agent ready."
echo "Example: open firefox, search claude.com"
echo "Emergency stop: slam the mouse into any screen corner."
while true; do
  echo
  read -p "What should I do? (blank = quit) > " task
  [ -z "$task" ] && break
  python owl_agent.py "$task" --plan || continue
  read -p "Run these steps? (y/N) > " ok
  case "$ok" in y|Y|yes) ;; *) echo "Skipped."; continue ;; esac
  WID=$(xdotool getactivewindow 2>/dev/null)
  python owl_agent.py "$task" --hide --use-last-plan
  [ -n "$WID" ] && xdotool windowactivate "$WID" 2>/dev/null
done
