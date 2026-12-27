# Automate Anything

**A local AI that uses your computer like a person does.** Tell it what to do in plain English, or show it once,
and it clicks, types, scrolls and waits for pages by itself. Fully offline, on one gaming laptop.

![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-orange)
![Windows | macOS | Linux](https://img.shields.io/badge/runs%20on-Windows%20%7C%20macOS%20%7C%20Linux-informational)
![8 GB VRAM](https://img.shields.io/badge/GPU-8%20GB%20VRAM-success)

> **Low VRAM by design.** Built and tested on an **RTX 4070 Laptop GPU (8 GB VRAM) with 32 GB RAM**. No cloud, no API bills.

![The Automate Anything GUI planning a task with the local Bonsai brain](docs/automate-anything-plan.png)

## What it's good at

- **Driving apps and websites that have no API:** browsers, chat sites, menus, dialogs, desktop programs.
- **Multi-step chores in one sentence:** `open firefox then search "weather tomorrow"`.
- **Your phone too, with [TwinDesk](https://github.com/InukaAsith/TwinDesk):** run tasks on your phone, watch it work
  from your phone, and get the result sent to your phone.
- **Learning from you:** do a task once while it watches, and next time it repeats your exact steps.
- **Getting better on its own:** every run becomes a lesson (what worked, or which step failed and why).
- **Accurate clicking with a small model:** a zoom search asks GUI-Owl on the full screen, then on zoomed crops, and
  clicks only when the answers agree.

## How it works

| Part | Model | Runs on |
|---|---|---|
| **Brain** (:8082), writes the steps | [Ternary-Bonsai-2.5-27B](https://huggingface.co/prism-ml/Ternary-Bonsai-2.5-27B-GGUF), 1-bit PTQ1_0 (6 GB) | GPU |
| **Eyes** (:8081), finds things on screen | [GUI-Owl-1.5-2B](https://huggingface.co/mPLUG/GUI-Owl-1.5-2B-Instruct) Q4_K_M + vision | CPU |
| **Memory** (optional) | [Hindsight](https://github.com/vectorize-io/hindsight) on :8888, plus a local `lessons.jsonl` | CPU |

Both models run in [PrismML's llama.cpp](https://github.com/PrismML-Eng/llama.cpp), which has the 1-bit kernels Bonsai needs.
If the brain isn't running, GUI-Owl writes the plan itself; if that fails, built-in rules do.

## Quick start

You need **Python 3.10+** and, for the brain on the GPU, an **NVIDIA GPU with 8 GB** (Macs use Metal; no GPU works too, just slower).

```bash
git clone https://github.com/aiemployeesvip/automate-anything
cd automate-anything
python -m venv .venv
```

| | Windows (PowerShell) | macOS / Linux |
|---|---|---|
| Activate | `.venv\Scripts\Activate.ps1` | `source .venv/bin/activate` |

```bash
pip install -r requirements.txt huggingface_hub
python setup_models.py          # downloads llama.cpp for your OS + GPU, Bonsai 2.5 and GUI-Owl (~7.5 GB)
python start_models.py          # starts the brain (:8082) and the eyes (:8081)
python automate_anything.py     # open http://127.0.0.1:8090
```

<details><summary><b>Per-OS notes</b></summary>

- **Windows 10/11:** nothing else to install. `setup_models.py` picks the CUDA build when it finds an NVIDIA GPU (plus the
  CUDA runtime files), otherwise the Vulkan build.
- **macOS:** allow your terminal (or Python) under *System Settings → Privacy & Security → Accessibility* **and**
  *Screen Recording*, otherwise it can't see the screen or move the mouse. Shortcuts like `press ctrl+l` become ⌘L automatically.
- **Linux:** use an **X11** session (Wayland blocks synthetic clicks). Install `xdotool` for window titles and typing accents:
  `sudo apt install xdotool python3-tk python3-dev`.

</details>

## Use it

### The Automate Anything GUI (easiest)
`python automate_anything.py`, then open **http://127.0.0.1:8090**:

1. **Tell it what to do:** type a task, press **See the steps**, then **Do it**. It minimizes the page and uses your mouse.
2. **Train it:** write what you're about to do, press **Start watching**, do it yourself, press **F12**.
3. **What it learned:** every lesson, newest first. **Learn from past runs** turns older logs into lessons.

To stop it at any time, move the mouse into a corner of the screen.

![Lessons it learned: one you taught by hand and one from its own run](docs/automate-anything-gui.png)

### The command line
```bash
python owl_agent.py "open firefox then search nba stats tonight"
python owl_agent.py "click the File menu, click Save As, type report.txt, press enter"
python owl_agent.py "ask claude \"whats new today\""          # quoted text is typed exactly
python owl_agent.py "open the text editor" --plan             # only show the steps
python owl_agent.py "search youtube for lofi music" --phone    # on your phone, through TwinDesk
python owl_agent.py --speed                                   # tokens-per-second test
```

**Step words it understands:** open · search / go to · click · double-click · right-click · type · press · scroll · wait ·
wait for "words" · ask / tell (chat sites). Separate steps with commas, "then", or "and".

## Your phone, with TwinDesk

![The Automate Anything GUI with "Run on", the live view and the TwinDesk card](docs/twindesk.png)

[TwinDesk](https://github.com/InukaAsith/TwinDesk) is a free, open-source app (GPL-3.0, by its own authors, not part of
this repo) that joins your computer and phone into one desk: your phone's screen shows in a window on the computer and
you drive it with the mouse and keyboard, and your computer's screen shows on your phone. Windows, macOS, Linux,
Android and iPhone (no app needed on iPhone: open `twindesk.local` in Safari). Automate Anything uses it for:

| | How |
|---|---|
| **Run tasks on your phone** | Set **Run on: my phone** (or `--phone`). It brings TwinDesk's phone window to the front, makes it big, and does the steps there: a click is a tap, the wheel scrolls, `press back` / `press home` are the phone's buttons, and `open <app>` goes to the home screen and taps the app (swiping up to all apps if needed). Phone tasks get their own plans and lessons ("on my phone: …"). |
| **Watch it work from your phone** | Open TwinDesk on your phone and look at your computer's screen. You can take over the mouse from there too. On the computer, the **Live view** card shows the screen while a task runs. |
| **Results on your phone** | Tick **Send the result to my phone**: when the task ends, a screenshot is sent to the phone and a one-line summary goes on its clipboard, through TwinDesk's Local API. |
| **Control your phone from the computer and the computer from your phone** | That's TwinDesk itself; it works the same with or without Automate Anything. |

**Set up (once):**
1. In the GUI's **Your phone (TwinDesk)** card press **Download TwinDesk** (or get it from its
   [releases](https://github.com/InukaAsith/TwinDesk/releases)): Linux gets the AppImage, Windows the portable .exe,
   macOS the .dmg (drag it to Applications). Then **Start TwinDesk**.
2. Install TwinDesk on your phone (Android app, or `twindesk.local` in Safari on iPhone) and pair: both show a code.
3. In TwinDesk on the computer, open your phone's **Screen**. That window is where phone tasks happen.
4. For results on your phone, turn on **General › Local API** in TwinDesk.

The card shows each step as a dot (installed · running · phone connected · phone window open). If it doesn't find
the phone window by itself, set `TWINDESK_PHONE_WINDOW` to part of its title (usually your phone's name).
Linux needs `xdotool` (X11) to bring the window forward.

## Train it: show it once

When you teach it, it records every click (with a small picture of the spot), what you typed, the keys you pressed and your
scrolling. GUI-Owl names each thing you clicked, and your actions become steps in the agent's own language:

```
click the menu button (three lines)
click the Print button
click Save to PDF
type "invoice-november"
press enter
```

- **Same task again:** it reuses your exact steps.
- **Other tasks:** the most relevant lessons go into the brain's prompt.
- **If the eyes weren't running while you taught it:** it clicks the exact spots you clicked.
- **The eyes learn too:** every click the eyes make is saved with the app, what it looked for, where it clicked, and whether the screen reacted. Next time the same thing is wanted in the same app, the eyes look at that spot first (faster, and fewer misses). If a remembered spot stops working, it's dropped and the eyes search the whole screen again.

| Where | What |
|---|---|
| `~/.local/share/gui-owl-agent/runs/` | one JSON log per run (plus the click pictures for taught runs) |
| `~/.local/share/gui-owl-agent/lessons.jsonl` | every lesson, always kept locally |
| `~/.local/share/gui-owl-agent/eyes_lessons.jsonl` | where the eyes found things, per app, and whether the click worked |
| Hindsight bank `gui-owl` | the same lessons (eyes lessons tagged `eyes`), searchable, when Hindsight is running |

`python owl_memory.py learn` turns logs into lessons; `python owl_memory.py list weather` shows lessons about "weather".

### Optional: Hindsight memory
```bash
python -m venv hindsight-venv
hindsight-venv/bin/pip install hindsight-api          # Windows: hindsight-venv\Scripts\pip install hindsight-api
# put the settings from hindsight.env.example into your environment, then:
hindsight-venv/bin/hindsight-api                      # :8888, uses the local Bonsai
```

## Settings

| Variable | Default | What it does |
|---|---|---|
| `OWL_BRAIN_URL` | `http://127.0.0.1:8082/v1/chat/completions` | where the brain is |
| `OWL_PLANNER_URL` | the brain | force another model to write the steps |
| `OWL_AUTOSTART` | `1` | start the models automatically if the brain is down (`0` = don't) |
| `OWL_NEW_TAB` | `1` | open web searches in a new tab |
| `OWL_LEARN` | `1` | log runs and save lessons (`0` = off) |
| `OWL_DATA` | `~/.local/share/gui-owl-agent` | where logs and lessons go |
| `OWL_KEEP_PICTURES` | `0` | keep the screenshots it looked at |
| `OWL_PLANNER_LORA` | `0` | plans are written with the brain's LoRA switched off for that request (a chat-style LoRA can wreck step writing); `1` keeps it |
| `TWINDESK_APP` | found by itself | where TwinDesk is installed |
| `TWINDESK_PHONE_WINDOW` | found by itself | part of the phone window's title |
| `MODELS`, `LLAMA_SERVER`, `BONSAI_MODEL`, ... | | see the top of `start_models.py` |

`python start_models.py --status` shows what's running; `--stop` stops it.

## Files

| File | What it is |
|---|---|
| `automate_anything.py` | the web page (Automate Anything GUI) |
| `owl_agent.py` | the agent: plans, then does each step and checks the screen reacted |
| `owl_zoom_click.py` | zoom-search clicking with GUI-Owl |
| `owl_memory.py` | teach mode, run logs, lessons, Hindsight |
| `twindesk.py` | TwinDesk: find / download / start it, the phone window, its Local API (send files, clipboard) |
| `desktop.py` | the OS-specific bits (window titles, opening apps, typing, shortcuts) for Windows, macOS and Linux |
| `setup_models.py` / `start_models.py` | download / start the model servers on any OS |

## Troubleshooting

- **"the brain isn't running":** `python start_models.py --status`; logs are in `~/.cache/ai-models/`.
- **It clicks the wrong thing:** teach it the task once; taught steps beat guesses.
- **Nothing happens on macOS:** give Accessibility and Screen Recording permission to your terminal or Python.
- **Out of GPU memory:** close other GPU apps. `start_models.py` already puts fewer layers on the GPU if Bonsai doesn't fit.

## Related projects
[Social Media Manager](https://github.com/aiemployeesvip/social-media-manager) ·
[AI Phone Studio](https://github.com/aiemployeesvip/ai-phone-studio) ·
[Motion Studio](https://github.com/aiemployeesvip/motion-studio)

## Licence
**PolyForm Noncommercial License 1.0.0** (see `LICENSE`).

- **Free for noncommercial use:** personal projects, hobbies, study, research, teaching, and use by charities, schools,
  public research groups and government bodies. You can change it and share your changes under the same licence.
- **No commercial use.** Using it to make money, in a business, or in a paid product or service needs a separate
  commercial licence from us: ask by opening an issue on this repository.
- Copies downloaded before 28 November 2026 were released under AGPL-3.0 and stay under AGPL-3.0; this licence applies
  from that date on.

The models keep their own licences; check their model cards. TwinDesk is a separate app with its own GPL-3.0 licence.
