#!/usr/bin/env bash
# Starts the GUI-Owl model server on port 8081 (used by GUI Owl Zoom Click).
MODEL=$HOME/models/gui-owl/GUI-Owl-1.5-2B-Instruct.i1-Q4_K_M.gguf
MMPROJ=$(ls $HOME/models/gui-owl/*mmproj*.gguf 2>/dev/null | head -1)
LOG=/tmp/gui-owl-server.log
pkill -f "llama-server.*--port 8080" && echo "Stopped the GUI-Decisions server (port 8080) to free GPU memory." && sleep 3

if curl -sf localhost:8081/v1/models >/dev/null; then
  echo "GUI-Owl server is already running on port 8081."
  read -p "Press Enter to close..."; exit 0
fi
if [ -z "$MMPROJ" ] || [ ! -f "$MODEL" ]; then
  echo "Could not find the GUI-Owl model and its vision (mmproj) file. This folder has:"
  ls -la $HOME/models/gui-owl/
  read -p "Press Enter to close..."; exit 1
fi
cd $HOME/llama.cpp || { read -p "llama.cpp folder not found. Enter to close."; exit 1; }

echo "Starting GUI-Owl server (model: $(basename "$MODEL"))..."
setsid nohup build/bin/llama-server \
  -m "$MODEL" --mmproj "$MMPROJ" \
  -ngl 99 -np 1 --ctx-size 16384 --host 127.0.0.1 --port 8081 \
  --image-min-tokens 1024 --image-max-tokens 4096 \
  > "$LOG" 2>&1 &

for i in $(seq 1 120); do
  curl -sf localhost:8081/v1/models >/dev/null && break
  sleep 1
done
if curl -sf localhost:8081/v1/models >/dev/null; then
  echo "GUI-Owl server is READY on port 8081. You can close this window; the server keeps running."
else
  echo "Server did not start. Last lines of the log ($LOG):"
  tail -20 "$LOG"
fi
read -p "Press Enter to close..."
