#!/usr/bin/env bash
# Desktop launcher for owl_zoom_click.py
cd "$(dirname "$0")" || exit 1
source ${OWL_VENV:-.venv}/bin/activate
if ! curl -sf localhost:8081/v1/models >/dev/null; then
  echo "The GUI-Owl server is not running on port 8081. Start it first, then open this again."
  read -p "Press Enter to close..."
  exit 1
fi
echo "GUI Owl Zoom Click ready."
while true; do
  echo
  read -p "What should I find? (blank = quit) > " target
  [ -z "$target" ] && break
  read -p "Mode: [d]ry run, [c]lick, [2] double-click  (default d) > " mode
  case "$mode" in
    c|C) extra="--act" ;;
    2)   extra="--act --double" ;;
    *)   extra="" ;;
  esac
  WID=$(xdotool getactivewindow 2>/dev/null)
  python owl_zoom_click.py "$target" --hide $extra
  [ -n "$WID" ] && xdotool windowactivate "$WID" 2>/dev/null
  if [ -z "$extra" ]; then
    xdg-open "$HOME/owl_zoom_debug/target.png" >/dev/null 2>&1 &
  fi
done
