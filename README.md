# GUI-Owl Agent (v9)

A local AI that **uses your computer like a person does**: it looks at the screen, decides where to click, types,
scrolls and waits for pages, from a plain-English instruction.

> **Low VRAM by design.** Everything here runs locally on one gaming laptop: **RTX 4070 Laptop GPU (8 GB VRAM) + 32 GB RAM**. No cloud, no API bills.

```
python owl_agent.py "open firefox then search nba stats tonight"
python owl_agent.py "ask claude \"whats new today\""
python owl_agent.py "click the File menu, click Save As, type report.txt, press enter"
```

## How it works

- **Brain (port 8082):** Ternary-Bonsai-2-27B (1-bit PTQ1_0 GGUF) turns your sentence into steps.
- **Eyes (port 8081):** GUI-Owl-1.5-2B (Q4_K_M + mmproj) finds where to click.
- **Zoom search** (`owl_zoom_click.py`): asks the eyes on a full screenshot, then on zoomed crops around the guess,
  and only clicks when the answers agree. This makes a small 2B vision model click accurately.
- **Fallbacks:** if the brain is down, GUI-Owl writes the plan; if that fails, built-in rules do.
- After each run the model caches are cleared and the screenshots deleted, and it prints tokens per second.

## What it's good at

- Driving real apps and websites with no API: browsers, chat sites, menus and dialogs.
- Multi-step chores in one sentence ("open X, search Y, click Z").
- Typing exactly what you put in quotes, accents included.
- Running fully offline on a mid-range laptop.

## Install: everything you need (Linux X11, about 7.5 GB of downloads)

### 1. System packages
```bash
sudo apt install git cmake build-essential python3-venv python3-tk python3-dev scrot xdotool wmctrl
# NVIDIA driver + CUDA toolkit 12.x for the GPU build
pip install -U "huggingface_hub[cli]"
```

### 2. Build llama.cpp (PrismML fork, needed for Bonsai's 1-bit format)
```bash
git clone https://github.com/PrismML-Eng/llama.cpp ~/llama.cpp
cmake -S ~/llama.cpp -B ~/llama.cpp/build -DGGML_CUDA=ON -DCMAKE_BUILD_TYPE=Release
cmake --build ~/llama.cpp/build -j --target llama-server
```

### 3. Download the models
| What | File | Size | Command |
|---|---|---|---|
| Eyes | GUI-Owl-1.5-2B-Instruct.i1-Q4_K_M.gguf | 1.11 GB | `hf download mradermacher/GUI-Owl-1.5-2B-Instruct-i1-GGUF GUI-Owl-1.5-2B-Instruct.i1-Q4_K_M.gguf --local-dir ~/models/gui-owl` |
| Eyes (vision) | GUI-Owl-1.5-2B-Instruct.mmproj-Q8_0.gguf | 0.45 GB | `hf download mradermacher/GUI-Owl-1.5-2B-Instruct-GGUF GUI-Owl-1.5-2B-Instruct.mmproj-Q8_0.gguf --local-dir ~/models/gui-owl` |
| Brain | Ternary-Bonsai-2-27B-PTQ1_0.gguf | 5.95 GB | `hf download prism-ml/Ternary-Bonsai-2-27B-gguf Ternary-Bonsai-2-27B-PTQ1_0.gguf --local-dir ~/models/bonsai` |

`start_models.sh` expects `~/models/bonsai/Ternary-Bonsai-2-27B-Uncensored-Heretic-PTQ1_0.gguf`, so edit `BONSAI_MODEL` at the top to the
file you downloaded. GUI-Owl runs on the CPU by default (`OWL_NGL=0`), so Bonsai gets the GPU.
The brain is optional: without it GUI-Owl writes the plan itself (slower and simpler).

### 4. Python
```bash
git clone https://github.com/aiemployeesvip/gui-owl-agent ~/gui-owl-agent && cd ~/gui-owl-agent
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

### 5. Run
```bash
./start_models.sh                                   # brain :8082, eyes :8081 (the agent also starts them itself if they're down)
.venv/bin/python owl_agent.py "open firefox then search nba stats tonight"
.venv/bin/python owl_agent.py "open firefox, search claude.com" --plan     # only show the steps
.venv/bin/python owl_agent.py --speed                                      # tokens-per-second test
```
`./owl_agent_launcher.sh` gives you a prompt: type a task, it shows the steps, and runs them only after you say yes.

Settings: `OWL_BRAIN_URL`, `OWL_PLANNER_URL`, `OWL_AUTOSTART=0`, `OWL_NEW_TAB=0`, `OWL_KEEP_PICTURES=1`.
It moves your real mouse and keyboard, so run it on a screen you're watching. Move the mouse to a screen corner to stop it (pyautogui failsafe).
Wayland isn't supported for clicking; log in with an X11 session.

## Licence
AGPL-3.0. Models keep their own licences; check their model cards.
