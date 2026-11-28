# GUI-Owl Agent (v9)

A local AI that **uses your computer like a person does**: it looks at the screen, decides where to click, types,
scrolls and waits for pages, from a plain-English instruction.

> **Low VRAM by design.** Everything here runs locally on one gaming laptop: **RTX 4070 Laptop GPU (8 GB VRAM) + 32 GB RAM**. No cloud, no API bills.

**Easiest: the Automate Anything GUI.** Run `python automate_anything.py` and open http://127.0.0.1:8090. Type what you want done,
or **train it by showing it once**.

```
python owl_agent.py "open firefox then search nba stats tonight"
python owl_agent.py "ask claude \"whats new today\""
python owl_agent.py "click the File menu, click Save As, type report.txt, press enter"
```

## How it works

- **Brain (port 8082):** **Ternary-Bonsai-2.5-27B** (1-bit PTQ1_0 GGUF, the agentic release: best tool-calling model under 10 GB) turns your sentence into steps.
- **Eyes (port 8081):** GUI-Owl-1.5-2B (Q4_K_M + mmproj) finds where to click.
- **Zoom search** (`owl_zoom_click.py`): asks the eyes on a full screenshot, then on zoomed crops around the guess,
  and only clicks when the answers agree. This makes a small 2B vision model click accurately.
- **Fallbacks:** if the brain is down, GUI-Owl writes the plan; if that fails, built-in rules do.
- After each run the model caches are cleared and the screenshots deleted, and it prints tokens per second.

## Train it: show it once, it learns

In the **Automate Anything GUI**, under *Train it*:
1. Write what you're about to do (for example "save this page as a PDF") and press **Start watching**.
2. Do the task yourself with your mouse and keyboard, as you normally would.
3. Press **F12** (or **Stop & learn**).

It records every click (with a small picture of where you clicked), what you typed, the keys you pressed and your scrolling.
GUI-Owl names each thing you clicked ("the File menu"), and your actions become steps in the agent's own language:
```
click the File menu
click the Print button
type "report.pdf"
press enter
```
Then it saves a **lesson**. Next time you ask for the same task, it uses your exact steps. For other tasks, the most relevant
lessons go into the brain's prompt. Every run it does by itself is logged and becomes a lesson too (what worked, or which
step failed and why), so it keeps getting better. All lessons are listed on the page.

- **Logs:** `~/.local/share/gui-owl-agent/runs/` (one JSON per run, plus the click pictures for taught runs).
- **Lessons:** `lessons.jsonl` in the same folder, and [Hindsight](https://github.com/vectorize-io/hindsight) memory bank
  `gui-owl` when Hindsight is running. Without Hindsight it still works, using the local file.
- **Command line:** `python owl_memory.py learn` turns logs into lessons; `python owl_memory.py list [words]` shows them.
  `OWL_LEARN=0` turns learning off for a run.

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
| Brain | Ternary-Bonsai-2.5-27B-PTQ1_0.gguf | 5.99 GB | `hf download prism-ml/Ternary-Bonsai-2.5-27B-GGUF Ternary-Bonsai-2.5-27B-PTQ1_0.gguf --local-dir ~/models/bonsai` |

`start_models.sh` uses Bonsai 2.5 from `~/models/bonsai/` (or any Bonsai 2 file already there; set `BONSAI_MODEL=` to use another). GUI-Owl runs on the CPU by default (`OWL_NGL=0`), so Bonsai gets the GPU.
The brain is optional: without it GUI-Owl writes the plan itself (slower and simpler).

### 4. Python
```bash
git clone https://github.com/aiemployeesvip/gui-owl-agent ~/gui-owl-agent && cd ~/gui-owl-agent
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

### 5. Memory (optional, recommended): Hindsight
```bash
python3 -m venv ~/.local/share/hindsight/venv && ~/.local/share/hindsight/venv/bin/pip install hindsight-api
cp hindsight.env.example ~/.local/share/hindsight/hindsight.env
set -a; . ~/.local/share/hindsight/hindsight.env; set +a; ~/.local/share/hindsight/venv/bin/hindsight-api   # :8888, uses Bonsai
```

### 6. Run
```bash
./start_models.sh                                   # brain :8082, eyes :8081 (the agent also starts them itself if they're down)
.venv/bin/python automate_anything.py               # the Automate Anything GUI: http://127.0.0.1:8090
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
