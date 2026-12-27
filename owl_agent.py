#!/usr/bin/env python3
"""
owl_agent.py - run multi-step instructions with GUI-Owl.

How it works:  you give a task -> the BRAIN (Bonsai, port 8082) writes the steps ->
this script does them, asking the EYES (GUI-Owl, port 8081) where to click.
If the brain isn't running, start_models.py (same folder) is run to start both models.
If the brain still can't be reached, GUI-Owl writes the plan itself, and if that fails too,
the built-in rules are used.

Example:
  python owl_agent.py "look up tonight's nba games"
  python owl_agent.py "open firefox, search claude.com" --rules   (skip the step maker)
  python owl_agent.py "open firefox then search nba stats tonight" --hide
  python owl_agent.py "click the File menu, click Save As, type report.txt, press enter"
  python owl_agent.py "open firefox, search claude.com" --plan     (only show the steps)
  python owl_agent.py --speed                                      (tokens-per-second test)

Steps are separated by commas, "then", or "and" (when "and" is followed by a command).
Commands it understands:
  open / launch / start X      find X's icon and open it (double-click on the desktop, click in a dock or panel)
  search X / go to X / visit X open a new browser tab, type X, press Enter, wait for the page to load
  click X / double-click X / right-click X
  type X                       type into whatever is focused (accents work too)
  press enter / press ctrl+l   press a key or key combo (Enter waits for the screen to settle)
  scroll down / scroll up 3    scroll the page
  wait 3                       wait some seconds
  wait for "NBA"               wait until the window title shows those words (fails if it never does)
  go to the X website          search for X, then click its official site in the results
  ask claude how its doing     click the chat box, type the message, check it showed up, press Enter,
                               wait for the reply. Your own words are sent; only it/its become you/your
                               ("how its doing" -> "How are you doing?").
Anything in quotes is typed exactly as written, never reworded:
  ask claude "whats new today"   type "Hello, World" in the search box

Settings (environment variables):
  OWL_PLANNER_URL / OWL_PLANNER_MODEL   force a specific model to write the steps
  OWL_BRAIN_URL                         where the brain is (default port 8082)
  OWL_AUTOSTART=0                       don't run start_models.py when the brain is down
  OWL_NEW_TAB=0                         type web addresses into the current tab instead of a new one
  OWL_KEEP_PICTURES=1                   keep the screenshots instead of deleting them

After each run the model servers' cache is cleared and the pictures are deleted
(kept until the next run when a step fails, so you can see where it looked).

Every run ends with a SPEED line: tokens per second for the step maker and for the looking calls.

Clicking uses the zoom search from owl_zoom_click.py (same folder).
"""
import json
import math
import os
import re
import subprocess
import sys
import time
import unicodedata

import numpy as np
import pyautogui
import requests
from PIL import ImageDraw

import desktop
import owl_memory
import twindesk
from owl_zoom_click import (AGREE_PX, OUT_DIR, ZOOM_FRACS, ask_point, crop_around,
                            grab, screen_change)

ADDRESS_BAR = "the address bar at the very top of the web browser window, where the web address is shown"
CHAT_BOX = "the message input box where you type a message to the chat assistant"
REPLY_MAX_SECS = 60
BROWSER_WORDS = ("firefox", "chrome", "chromium", "brave", "edge", "opera")
ADDRESS_BAR_MAX_Y = 0.20     # the address bar is in the top 20% of the screen
BROWSER_APPS = ("firefox", "chrome", "google chrome", "chromium", "brave", "browser", "web browser")
NOT_A_WINDOW = ("desktop", "")
OPEN_MAX_SECS = 25
RETRIES = 2                 # extra tries when a click gets no reaction
WHOLE_CHANGE = 0.4          # whole-screen change that counts as a reaction
LOCAL_CHANGE = 1.5          # change right around the click that counts as a reaction
SEARCH_TITLES = ("google search", "- search", "search results", "- bing", "at duckduckgo", "- yahoo search")
FIELD_WORDS = re.compile(r"(?i)\b(box|field|bar|input|text ?area|textbox)\b")
TYPE_INTERVAL = 0.05
SETTLE_MAX_SECS = 15
PAGE_LOAD_SECS = 20         # how long to wait for the window title to show the new page
WAITFOR_SECS = 20           # how long "wait for <words>" waits
TYPED_MIN_PIXELS = 150      # pixels that must change near a text box to count as "the typed text showed up"
TYPED_BAND = 60             # half-height (px) of that band
KEY_SETTLE_SECS = 8         # how long to wait for the screen to settle after pressing Enter
NEW_TAB = os.environ.get("OWL_NEW_TAB", "1") != "0"
NEW_WINDOW_CHANGE = 3.0     # whole-screen change big enough to mean a new window showed up
# How apps are started on Windows / macOS / Linux lives in desktop.py (APPS).
AGAIN = re.compile(r"(?i)^\s*(?:(?:please\s+)?(?:do|run|try)\s+(?:it|that)\s+again|again|retry|try again|repeat(?:\s+that)?)\W*$")

COMMANDS = r"(?:open|launch|start|search|go to|visit|navigate to|type|press|hit|click|double[- ]?click|right[- ]?click|tap|select|wait|scroll|ask|tell)"
SPLIT = re.compile(r"\s*(?:,|;|\bthen\b|\band then\b|\b(?:and|n|&)\b(?=\s+" + COMMANDS + r"\b))\s*", re.I)

KEY_NAMES = {"return": "enter", "esc": "escape", "del": "delete", "control": "ctrl",
             "page down": "pagedown", "page up": "pageup", "spacebar": "space"}


# ---------- tokens per second ----------
# Every model call goes through requests.post, so we wrap it once and read the token counts
# the server sends back (llama.cpp "timings", OpenAI-style "usage", or Ollama's eval counts).

STATS = {"planner": [], "vision": []}
_KIND = ["vision"]          # which kind of call is happening right now
_CALLS = [0]                # how many calls have reported token counts
_LAST = {}
_real_post = requests.post


def token_stats(data, secs):
    if not isinstance(data, dict):
        return None
    t = data.get("timings") or {}
    u = data.get("usage") or {}
    out = t.get("predicted_n") or u.get("completion_tokens") or data.get("eval_count")
    if not out:
        return None
    prompt = t.get("prompt_n") or u.get("prompt_tokens") or data.get("prompt_eval_count") or 0
    gen = t.get("predicted_per_second")
    pp = t.get("prompt_per_second")
    if gen is None and data.get("eval_duration"):
        gen = data["eval_count"] / (data["eval_duration"] / 1e9)
    if pp is None and data.get("prompt_eval_duration"):
        pp = (data.get("prompt_eval_count") or 0) / (data["prompt_eval_duration"] / 1e9)
    return {"out": int(out), "prompt": int(prompt), "gen_tps": gen, "prompt_tps": pp,
            "wall_tps": out / secs if secs > 0 else None, "secs": secs}


def _counting_post(*args, **kwargs):
    t0 = time.perf_counter()
    r = _real_post(*args, **kwargs)
    secs = time.perf_counter() - t0
    if not kwargs.get("stream"):
        try:
            rec = token_stats(r.json(), secs)
        except Exception:
            rec = None
        if rec:
            STATS[_KIND[0]].append(rec)
            _LAST.clear()
            _LAST.update(rec)
            _CALLS[0] += 1
    return r


requests.post = _counting_post


def tps_text(r):
    if r.get("gen_tps"):
        return f"{r['gen_tps']:.0f} tok/s"
    if r.get("wall_tps"):
        return f"~{r['wall_tps']:.0f} tok/s"
    return "? tok/s"


def speed_note(calls_before):
    """', 12 tok, 85 tok/s' if a model call reported tokens since calls_before."""
    if _CALLS[0] > calls_before and _LAST:
        return f", {_LAST['out']} tok, {tps_text(_LAST)}"
    return ""


def speed_summary():
    out = {}
    for kind, recs in STATS.items():
        if not recs:
            continue
        toks = sum(r["out"] for r in recs)
        secs = sum(r["secs"] for r in recs)
        gen = [r["gen_tps"] for r in recs if r["gen_tps"]]
        pp = [r["prompt_tps"] for r in recs if r["prompt_tps"]]
        out[kind] = {"calls": len(recs), "out_tokens": toks,
                     "prompt_tokens": sum(r["prompt"] for r in recs),
                     "gen_tps": round(sum(gen) / len(gen), 1) if gen else None,
                     "prompt_tps": round(sum(pp) / len(pp), 1) if pp else None,
                     "wall_tps": round(toks / secs, 1) if secs else None,
                     "model_secs": round(secs, 1)}
    return out


def print_speed(summary):
    names = {"planner": "step maker", "vision": "looking"}
    if not summary:
        print("\nSPEED: the model server didn't send back any token counts", flush=True)
        return
    print("\nSPEED:", flush=True)
    for kind, s in summary.items():
        line = f"   {names[kind]}: {s['calls']} call(s), {s['out_tokens']} tokens out"
        if s["gen_tps"]:
            line += f", {s['gen_tps']} tok/s generating"
        if s["prompt_tps"]:
            line += f", {s['prompt_tps']} tok/s reading the prompt"
        line += f" ({s['wall_tps']} tok/s overall incl. prompt, {s['model_secs']}s in the model)"
        print(line, flush=True)
    if "vision" not in summary:
        print("   looking: no token counts seen (fine if no clicks ran; otherwise owl_zoom_click.py "
              "may not call requests.post)", flush=True)


def emit_result(payload):
    payload["speed"] = speed_summary()
    print_speed(payload["speed"])
    print("RESULT " + json.dumps(payload), flush=True)


# ---------- understanding the instruction ----------

def clean(text):
    return text.strip().strip("\"'\u201c\u201d").strip()


def plain(text):
    """Drop accents: 'Nović' -> 'Novic'."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


# Text in quotes is always used exactly as written.  "double", “curly”, or 'single'
# (a single quote only counts when it wraps the text, so the apostrophe in "it's" is left alone).
QUOTED = re.compile(r"\"([^\"]+)\"|\u201c([^\u201d]+)\u201d|(?<!\w)'([^']+?)'(?!\w)")


def quoted_parts(text):
    """Every quoted piece of text, in order, exactly as written (quote marks removed)."""
    return [next(g for g in m.groups() if g is not None) for m in QUOTED.finditer(text)]


def mask_quotes(text):
    """Same length as text, but everything inside quotes is blanked out, so splitting and
    command-matching never look inside quoted text. Positions still line up with the original."""
    return QUOTED.sub(lambda m: m.group(0)[0] + "\x00" * (len(m.group(0)) - 2) + m.group(0)[-1], text)


def split_outside_quotes(pattern, text):
    """re.split, but never splits inside quoted text."""
    masked, parts, start = mask_quotes(text), [], 0
    for m in pattern.finditer(masked):
        if m.start() == m.end():
            continue
        parts.append(text[start:m.start()])
        start = m.end()
    parts.append(text[start:])
    return parts


def make_message(verb, text):
    """Turn the words after 'ask claude' into the message to send.
    Quoted text is sent exactly as written. Otherwise the person's own words are kept and only
    the point of view is flipped so the message speaks to Claude:
      'how its doing'          -> 'How are you doing?'
      'how its day is going'   -> 'How is your day going?'
      'if it can help me'      -> 'Can you help me?'
      'what it thinks of rust' -> 'What do you think of rust?'
    Nothing is reworded or swapped for synonyms."""
    q = quoted_parts(text)
    if q:
        return q[0]
    msg = text.strip()
    # 'how its going' is the idiom "how's it going", not a question about Claude going somewhere
    msg = re.sub(r"(?i)\bhow\s+(?:it's|its|it is|is it)\s+going\b", "how's it going", msg)
    # 'how its doing' / 'how it is feeling' -> 'how are you doing'
    msg = re.sub(r"(?i)\bhow\s+(?:it's|its|it is|is it|he's|she's|he is|she is)\s+(?=\w+ing\b)",
                 "how are you ", msg)
    # 'its' typed for "it's": 'what its up to' -> 'what you're up to'
    msg = re.sub(r"(?i)\bits\s+(?=(?:up|not|been|\w+ing)\b)", "you're ", msg)
    # yes/no questions: 'if it can help' -> 'Can you help'
    yes_no = {"can": "Can you", "could": "Could you", "will": "Will you", "would": "Would you",
              "is": "Are you", "has": "Have you", "knows": "Do you know", "likes": "Do you like"}
    msg = re.sub(r"(?i)\b(?:if|whether)\s+(?:it|he|she)\s+(can|could|will|would|is|has|knows|likes)\b",
                 lambda m: yes_no[m.group(1).lower()], msg)
    # 'if its ok to ...' is about "it" in general; 'if its awake' is about Claude
    msg = re.sub(r"(?i)\b(?:if|whether)\s+(?:it's|its|it is)\s+(\w+)\s+to\b", r"Is it \1 to", msg)
    msg = re.sub(r"(?i)\b(?:if|whether)\s+(?:it's|its|he's|she's)\b", "Are you", msg)
    # 'what it thinks' -> 'what do you think'
    msg = re.sub(r"(?i)\b(what|why|how|where|when|who)\s+(?:it|he|she)\s+(?!is\b|has\b|was\b|does\b)(\w+?)s\b",
                 r"\1 do you \2", msg)
    msg = re.sub(r"(?i)\b(?:it's|it is|he's|he is|she's|she is)\b", "you're", msg)
    msg = re.sub(r"(?i)\b(?:its|his)\b", "your", msg)
    # 'how your day is going' -> 'how is your day going'
    msg = re.sub(r"(?i)^(how|what|why|where|when)\s+(your\s+\w+)\s+is\s+(\w+ing)\b", r"\1 is \2 \3", msg)
    # 'what your favorite color is' -> 'what is your favorite color'
    msg = re.sub(r"(?i)^(how|what|why|where|when|who)\s+(your(?:\s+\w+){1,3}?)\s+is\W*$", r"\1 is \2", msg)
    if not msg:
        return msg
    msg = msg[0].upper() + msg[1:]
    if verb == "ask" and not msg.endswith(("?", ".", "!")):
        msg += "?"
    return msg


def parse_step(text):
    t = text.strip().rstrip(".")
    m = re.match(r"(?i)^(?:please\s+)?(?:open|launch|start)\s+(?:up\s+)?(?:the\s+|my\s+)?(.+?)(?:\s+(?:app|application|icon))?$", t)
    if m:
        return {"do": "open", "what": clean(m.group(1))}
    m = re.match(r"(?i)^(?:search(?:\s+for)?|google|look\s+up|go\s+to|visit|navigate\s+to)\s+(.+)$", t)
    if m:
        what = clean(m.group(1))
        site = re.match(r"(?i)^(?:the\s+)?(.+?)(?:'s)?\s+(?:web\s*site|site|home\s*page)$", what)
        if site:
            return {"do": "site", "what": site.group(1)}
        return {"do": "search", "what": what}
    m = re.match(r"(?i)^(ask|tell)\s+(?:claude|chatgpt|gemini|copilot|it|him|her|them|the\s+\w+)\s+(?:to\s+|that\s+)?(.+)$", t)
    if m:
        verb = "tell" if re.search(r"(?i)\bto\s+$", t[:m.start(2)]) else m.group(1).lower()
        return {"do": "chat", "what": make_message(verb, m.group(2))}
    m = re.match(r"(?i)^ask\s+(.+)$", t)          # 'ask how its doing' (no 'claude' / 'it')
    if m:
        return {"do": "chat", "what": make_message("ask", m.group(1))}
    m = re.match(r"(?i)^type\s+(?:in\s+)?[\"\u201c](.+?)[\"\u201d]\s*(?:(?:in|into)\s+(.+))?$", t)
    if m:
        return {"do": "type", "what": m.group(1), "into": clean(m.group(2)) if m.group(2) else ""}
    m = re.match(r"(?i)^type\s+(.+?)\s+(?:in|into)\s+((?:the\s+)?.+?\b(?:box|field|bar|area))$", t)
    if m:
        return {"do": "type", "what": clean(m.group(1)), "into": m.group(2)}
    m = re.match(r"(?i)^type\s+(?:in\s+)?(.+)$", t)
    if m:
        return {"do": "type", "what": clean(m.group(1)), "into": ""}
    m = re.match(r"(?i)^(?:press|hit)\s+(?:the\s+)?(.+?)(?:\s+key)?$", t)
    if m:
        return {"do": "key", "what": clean(m.group(1)).lower()}
    m = re.match(r"(?i)^double[- ]?click\s+(?:on\s+)?(.+)$", t)
    if m:
        return {"do": "double", "what": clean(m.group(1))}
    m = re.match(r"(?i)^right[- ]?click\s+(?:on\s+)?(.+)$", t)
    if m:
        return {"do": "right", "what": clean(m.group(1))}
    m = re.match(r"(?i)^(?:click|tap|select)\s+(?:on\s+)?(.+)$", t)
    if m:
        return {"do": "click", "what": clean(m.group(1))}
    m = re.match(r"(?i)^scroll\s+(up|down)(?:\s+(\d+))?", t)
    if m:
        return {"do": "scroll", "what": m.group(1).lower(), "n": int(m.group(2) or 1)}
    m = re.match(r"(?i)^wait(?:\s+for)?\s+(\d+(?:\.\d+)?)\s*(?:s|secs?|seconds?)?$", t)
    if m:
        return {"do": "wait", "what": float(m.group(1))}
    m = re.match(r"(?i)^wait\s+(?:for|until)\s+(?:the\s+(?:window\s+)?title\s+(?:to\s+)?(?:shows?|says?|has)\s+)?(.+)$", t)
    if m:
        what = clean(m.group(1))
        if re.search(r"(?i)\bto\s+(?:load|finish|open|appear)\b|^(?:it|a bit|a moment|a second)$", what):
            return {"do": "wait", "what": 3.0}
        return {"do": "waitfor", "what": what}
    if re.match(r"(?i)^wait$", t):
        return {"do": "wait", "what": 2.0}
    return {"do": "unknown", "what": t}


FOLLOW_ON = re.compile(r"(?i)^(.+?)\s+((?:search|google|look up|go to|visit|navigate to|type|press|hit|ask|tell)\b.*)$")
ALIASES = {"fire fox": "firefox", "file manager": "files", "chrome": "google chrome"}


def parse(instruction):
    parts = [p for p in split_outside_quotes(SPLIT, instruction) if p and p.strip()]
    steps = []
    for p in parts:
        s = parse_step(p)
        # "open firefox search claude.com" (no comma): split the follow-on command off the app name
        while s["do"] == "open":
            m = FOLLOW_ON.match(s["what"])
            if not m:
                break
            steps.append({"do": "open", "what": m.group(1)})
            s = parse_step(m.group(2))
        steps.append(s)
    for s in steps:
        if s["do"] == "open":
            s["what"] = ALIASES.get(s["what"].lower(), s["what"])
    return steps


def describe(step):
    d, w = step["do"], step["what"]
    if d == "wait":
        return f"wait {w:g} seconds"
    if d == "scroll":
        n = step.get("n", 1)
        return f"scroll {w}" + (f" x{n}" if n > 1 else "")
    return {
        "open": f"open {w} " + ("(home screen, then tap its icon)" if PHONE["on"] else "(start it by its command, or double-click its icon)"),
        "site": f"search for {w}, then click the official {w} website in the results",
        "chat": f"click the message box, type {w!r}, press Enter, wait for the reply",
        "search": (f"open a new tab, type {w!r}, press Enter, wait for the page" if NEW_TAB
                   else f"click the address bar, type {w!r}, press Enter, wait for the page"),
        "type": (f"click {step['into']}, then type {w!r}" if step.get("into") else f"type {w!r}"),
        "key": f"press {w}",
        "click": f"click {w}",
        "double": f"double-click {w}",
        "right": f"right-click {w}",
        "waitfor": f"wait until the window title shows {w!r}",
        "unknown": f"?? I don't understand {w!r}",
    }[d]


# ---------- seeing and acting ----------

LAST_LOOK = {}   # what the eyes last found, so the click's outcome can be taught to them (owl_memory.eyes_save)


def locate(target, tag, passes=2, use_memory=True):
    """Zoom search for target. Returns (mouse_x, mouse_y, screen_x, screen_y) or None.
    If the eyes were taught where target is in this app, they look around that spot first."""
    screen = grab()
    W, H = screen.size
    title = window_title()
    px = py = None
    fracs = ZOOM_FRACS
    taught = owl_memory.eyes_recall(title, target) if use_memory and os.environ.get("OWL_LEARN", "1") != "0" else None
    if taught:
        hx, hy = round(taught[0] * (W - 1)), round(taught[1] * (H - 1))
        crop, left, top, cw, ch = crop_around(screen, hx, hy, ZOOM_FRACS[0])
        n0 = _CALLS[0]
        pt, reply, secs = ask_point(crop, target)
        if pt is not None:
            px, py = left + round(pt[0] * (cw - 1)), top + round(pt[1] * (ch - 1))
            fracs = ZOOM_FRACS[1:]
            print(f"   look 1 (taught spot ({hx},{hy})): {reply!r} -> ({px},{py}) ({secs:.1f}s{speed_note(n0)})", flush=True)
        else:
            print("   taught spot: not seen there, looking at the whole screen", flush=True)
    if px is None:
        n0 = _CALLS[0]
        pt, reply, secs = ask_point(screen, target)
        print(f"   look 1: {reply!r} ({secs:.1f}s{speed_note(n0)})", flush=True)
        if pt is None:
            LAST_LOOK.clear()
            return None
        px, py = round(pt[0] * (W - 1)), round(pt[1] * (H - 1))
    for n, frac in enumerate(fracs[:passes - 1], start=2):
        crop, left, top, cw, ch = crop_around(screen, px, py, frac)
        n0 = _CALLS[0]
        pt, reply, secs = ask_point(crop, target)
        if pt is None:
            break
        nx, ny = left + round(pt[0] * (cw - 1)), top + round(pt[1] * (ch - 1))
        moved = math.dist((nx, ny), (px, py))
        if moved > max(cw, ch) * 0.45:
            break
        px, py = nx, ny
        print(f"   look {n}: refined to ({px},{py}), moved {moved:.0f}px ({secs:.1f}s{speed_note(n0)})", flush=True)
        if moved <= AGREE_PX:
            break
    mark = screen.copy()
    d = ImageDraw.Draw(mark)
    d.ellipse((px - 14, py - 14, px + 14, py + 14), outline=(255, 0, 0), width=4)
    mark.save(os.path.join(OUT_DIR, f"{tag}.png"))
    MW, MH = pyautogui.size()
    LAST_LOOK.clear(); LAST_LOOK.update(title=title, target=target, x=px / max(W - 1, 1), y=py / max(H - 1, 1))
    return round(px * MW / W), round(py * MH / H), px, py


def teach_eyes(ok):
    """Tell the eyes whether their last find was right (the click made the screen react)."""
    if LAST_LOOK and os.environ.get("OWL_LEARN", "1") != "0":
        owl_memory.eyes_save(LAST_LOOK["title"], LAST_LOOK["target"], LAST_LOOK["x"], LAST_LOOK["y"], ok)
        LAST_LOOK.clear()


def region(sx, sy, W, H):
    if sy < H * 0.05:
        return "top panel"
    if sy > H * 0.945:
        return "bottom dock"
    if sx < W * 0.05 or sx > W * 0.95:
        return "side dock"
    return "desktop"


def type_text(text):
    """Type any text (accents too) on Windows, macOS or Linux."""
    desktop.type_text(text, TYPE_INTERVAL)


# ---------- did anything happen? ----------

def change_scores(before, after, sx=None, sy=None):
    """(whole-screen change, change in a 240px box around the click point)."""
    whole = screen_change(before, after)
    local = 0.0
    if sx is not None:
        W, H = before.size
        box = (max(0, sx - 120), max(0, sy - 120), min(W, sx + 120), min(H, sy + 120))
        a = np.asarray(before.crop(box).convert("L"), dtype=np.int16)
        b = np.asarray(after.crop(box).convert("L"), dtype=np.int16)
        local = float(np.mean(np.abs(a - b)))
    return whole, local


def wait_for_change(before, max_secs, sx=None, sy=None, need_whole=False):
    """Wait until the screen changes (whole screen, or near the click), then until it stops changing.
    Returns (changed, seconds, whole_score, local_score)."""
    start = time.time()
    changed, last, calm = False, grab(), 0
    whole = local = 0.0
    while time.time() - start < max_secs:
        time.sleep(0.5)
        now = grab()
        if not changed:
            whole, local = change_scores(before, now, sx, sy)
            if whole > WHOLE_CHANGE or (not need_whole and local > LOCAL_CHANGE):
                changed = True
        if changed:
            if screen_change(last, now) < 0.3:
                calm += 1
                if calm >= 2:
                    break
            else:
                calm = 0
        last = now
    return changed, time.time() - start, whole, local


def click_and_check(hit, kind, max_secs, need_whole=False):
    """Move to the target, take the 'before' picture there (so hover effects don't count),
    click, and report whether the screen reacted."""
    x, y, sx, sy = hit
    pyautogui.moveTo(x, y, duration=0.6, tween=pyautogui.easeInOutQuad)
    time.sleep(0.35)
    before = grab()
    if kind == "double":
        pyautogui.doubleClick(x, y, interval=0.15)
    elif kind == "right":
        pyautogui.rightClick(x, y)
    else:
        pyautogui.click(x, y)
    changed, secs, whole, local = wait_for_change(before, max_secs, sx, sy, need_whole)
    print(f"   screen reaction: {'YES' if changed else 'none'} "
          f"(whole {whole:.2f}, near click {local:.2f}, {secs:.1f}s)", flush=True)
    return changed


def window_title():
    return desktop.window_title()


def wait_for_title(ok, max_secs):
    """Poll the window title until ok(title) is true. Returns the title, or '' on timeout."""
    start = time.time()
    while time.time() - start < max_secs:
        t = window_title()
        if t and ok(t):
            return t
        time.sleep(0.5)
    return ""


def title_has_words(title, words):
    t = plain(title).lower()
    return all(w in t for w in plain(words).lower().split())


def looks_like_address(text):
    return bool(re.match(r"(?i)^(https?://)?[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?(/\S*)?$", text.strip()))


def site_root(domain):
    """'www.nba.com' -> 'nba', 'stats.nba.com' -> 'nba', 'bbc.co.uk' -> 'bbc'."""
    parts = [p for p in domain.lower().split(".") if p and p != "www"]
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "ac", "edu"):
        return parts[-3]
    return parts[-2] if len(parts) >= 2 else (parts[0] if parts else "")


def is_search_title(title):
    return any(k in title.lower() for k in SEARCH_TITLES)


def press(keys):
    k = KEY_NAMES.get(keys, keys)
    parts = [KEY_NAMES.get(p.strip(), p.strip()) for p in re.split(r"\s*\+\s*", k)]
    if desktop.IS_MAC:   # ctrl+c on a Mac means command+c
        parts = ["command" if p in ("ctrl", "cmd") else p for p in parts]
    elif any(p in ("cmd", "command") for p in parts):
        parts = ["ctrl" if p in ("cmd", "command") else p for p in parts]
    if len(parts) > 1:
        pyautogui.hotkey(*parts)
    else:
        pyautogui.press(parts[0])


# ---------- steps ----------

def do_click(tag, target, kind, max_secs=6):
    """Find and click target; if nothing reacts, look again more carefully and retry.
    Text boxes often barely change when clicked (just a blinking cursor), so those get
    one careful click and no retries."""
    spot = re.match(r"(?i)the spot at \((\d+), (\d+)\)", target)
    if spot:   # a step you taught while the eyes were off: click exactly where you clicked
        x, y = int(spot.group(1)), int(spot.group(2))
        W, H = grab().size
        MW, MH = pyautogui.size()
        reacted = click_and_check((x, y, round(x * W / MW), round(y * H / MH)), kind, max_secs)
        return True, "clicked the spot you showed it" + ("" if reacted else " (no visible reaction)")
    if kind == "click" and FIELD_WORDS.search(target):
        hit = locate(target, tag, passes=3)
        if hit is None:
            return False, f"couldn't find {target!r}"
        reacted = click_and_check(hit, kind, 2)
        return True, "clicked into the field" + ("" if reacted else " (no visible reaction; a type step will check it)")
    for attempt in range(1, RETRIES + 2):
        passes = 2 if attempt == 1 else 3
        if attempt > 1:
            print(f"   retry {attempt - 1}: looking again more carefully (zoom passes {passes})", flush=True)
        hit = locate(target, f"{tag}_try{attempt}", passes=passes, use_memory=(attempt == 1))
        if hit is None:
            continue
        this_kind = "double" if (kind == "click" and attempt == 2) else kind
        if this_kind != kind:
            print("   single click did nothing; trying a double-click", flush=True)
        if click_and_check(hit, this_kind, max_secs):
            teach_eyes(True)
            how = " with a double-click" if this_kind != kind else ""
            return True, "clicked" + how + (f" (on try {attempt})" if attempt > 1 else "")
        teach_eyes(False)
    return False, f"clicked {target!r} {RETRIES + 1} times but the screen never reacted"


def window_appeared(name, title_before, max_secs, screen_before=None):
    """Wait for the app's window to come to the front. Returns the new title, or '' on timeout.
    Some windows (native Wayland apps like GNOME Terminal) can't be read by xdotool, so a big
    whole-screen change also counts as the window appearing."""
    want_browser = name.lower() in BROWSER_APPS
    start = time.time()
    while time.time() - start < max_secs:
        title = window_title()
        if title and title != title_before and title.lower() not in NOT_A_WINDOW:
            if not want_browser or is_browser_title(title):
                return title
        if screen_before is not None and not want_browser:
            if screen_change(screen_before, grab()) > NEW_WINDOW_CHANGE:
                return title or "(window title not readable)"
        time.sleep(0.5)
    return ""


def launch_command(name):
    """The command that starts this app on this system (see desktop.py)."""
    return (desktop.app_commands(name) or [None])[0]


def do_open(tag, name):
    title_before = window_title()
    if name.lower() in title_before.lower() or (name.lower() in BROWSER_APPS and is_browser_title(title_before)):
        return True, f"{name} is already open and in front ({title_before!r})"

    # Starting the app by its command is far more reliable than finding its icon.
    screen_before = grab()
    cmd = desktop.launch(name)
    if cmd:
        print(f"   started {name} with {cmd!r}", flush=True)
        print(f"   waiting up to {OPEN_MAX_SECS}s for the {name} window...", flush=True)
        title = window_appeared(name, title_before, OPEN_MAX_SECS, screen_before)
        if title:
            wait_for_change(grab(), 4)      # let it finish drawing
            return True, f"opened {name} ({title!r})"
        print(f"   no {name} window showed up; trying its icon instead", flush=True)
        title_before = window_title()

    target = f"the {name} icon"
    W, H = grab().size
    for attempt in range(1, RETRIES + 2):
        passes = 2 if attempt == 1 else 3
        hit = locate(target, f"{tag}_try{attempt}", passes=passes)
        if hit is None:
            continue
        where = region(hit[2], hit[3], W, H)
        kind = "double" if attempt != 2 else "click"   # double-click icons; single only as the backup try
        print(f"   try {attempt}: icon is in the {where} -> {kind}", flush=True)
        screen_before = grab()
        reacted = click_and_check(hit, kind, 3)
        print(f"   waiting up to {OPEN_MAX_SECS}s for the {name} window...", flush=True)
        title = window_appeared(name, title_before, OPEN_MAX_SECS, screen_before)
        if title:
            wait_for_change(grab(), 4)      # let it finish drawing
            return True, f"opened {name} ({title!r})" + (f" on try {attempt}" if attempt > 1 else "")
        if reacted and attempt >= 2:
            # Something happened (launch animation, icon highlight) - clicking more could open it twice.
            return False, f"clicked the {name} icon and something reacted, but no {name} window came up within {OPEN_MAX_SECS}s"
    return False, f"couldn't get {name} to open after {RETRIES + 1} tries"


def type_into_address_bar(text):
    pyautogui.hotkey(desktop.MOD, "a")
    type_text(text)
    time.sleep(0.4)
    pyautogui.press("enter")


def is_browser_title(title):
    return any(b in title.lower() for b in BROWSER_WORDS)


def ensure_browser(tag):
    """Web steps need a browser in front. If none is, open Firefox first."""
    title = window_title()
    if is_browser_title(title):
        print(f"   browser in front: {title!r}", flush=True)
        return True, ""
    print(f"   no browser in front ({title!r}) - opening Firefox first", flush=True)
    ok, note = do_open(tag + "_browser", "firefox")
    if not ok:
        return False, "no web browser was open, and opening Firefox failed: " + note
    time.sleep(1)
    if not is_browser_title(window_title()):
        return False, "opened something, but the window in front still isn't a browser"
    return True, ""


def focus_address_bar(tag):
    """Find the address bar on screen and click it; fall back to Ctrl+L."""
    H = grab().size[1]
    for attempt, passes in ((1, 2), (2, 3)):
        h = locate(ADDRESS_BAR, f"{tag}_bar{attempt}", passes=passes)
        if h is not None and h[3] < H * ADDRESS_BAR_MAX_Y:
            pyautogui.moveTo(h[0], h[1], duration=0.6, tween=pyautogui.easeInOutQuad)
            time.sleep(0.25)
            pyautogui.click(h[0], h[1])
            return
        if h is not None:
            print(f"   that guess (y={h[3]}) is too low to be an address bar; looking again", flush=True)
    print("   couldn't see the address bar; using the browser's keyboard shortcut (Ctrl+L) instead", flush=True)
    pyautogui.hotkey(desktop.MOD, "l")


def do_search(tag, text):
    is_address = looks_like_address(text)
    typed = text if (not is_address or text.lower().startswith("http")) else "https://" + text
    domain = re.sub(r"(?i)^https?://", "", text).split("/")[0].lower()

    ok, note = ensure_browser(tag)
    if not ok:
        return False, note

    if NEW_TAB:
        # A new tab leaves whatever page is open (like a chat) alone, and its address bar is already selected.
        print("   opening a new tab", flush=True)
        pyautogui.hotkey(desktop.MOD, "t")
        time.sleep(0.8)
    else:
        focus_address_bar(tag)
        time.sleep(0.5)
    start_title = window_title()

    before = grab()
    type_into_address_bar(typed)
    changed, secs, _, _ = wait_for_change(before, SETTLE_MAX_SECS, need_whole=True)
    if not changed:
        print("   page didn't change; trying again with the keyboard shortcut for the address bar", flush=True)
        pyautogui.hotkey(desktop.MOD, "l")
        time.sleep(0.4)
        before = grab()
        type_into_address_bar(typed)
        changed, secs, _, _ = wait_for_change(before, SETTLE_MAX_SECS, need_whole=True)
        if not changed:
            return False, "typed into the address bar but the page never changed"

    # The screen settling isn't proof the page loaded (the address dropdown alone changes the screen).
    # The window title is: wait for it to change to the new page.
    if is_address:
        root = site_root(domain)
        want = lambda t: t != start_title and (root in plain(t).lower() or is_search_title(t))
    else:
        want = lambda t: t != start_title
    title = wait_for_title(want, PAGE_LOAD_SECS)
    now = window_title()
    print(f"   window title: {start_title!r} -> {now!r}", flush=True)
    if not title:
        if now == start_title:
            return False, f"typed {typed!r} and pressed Enter, but the page never loaded (title stayed {now!r})"
        print(f"   the title changed but doesn't mention {site_root(domain)!r}; carrying on", flush=True)
        title = now
    if not is_browser_title(title):
        return False, f"after typing the address, the active window isn't a browser ({title!r})"

    if not is_address:
        return True, f"searched ({title!r})"
    if not is_search_title(title):
        return True, f"went to {domain} ({title!r})"

    print("   that's a search results page, not the site - clicking the result link", flush=True)
    results_title = title
    ok, note = do_click(tag + "_result", f"the search result link to {domain}", "click", max_secs=SETTLE_MAX_SECS)
    if not ok:
        return False, f"ended up on search results and couldn't click the {domain} link"
    title = wait_for_title(lambda t: t != results_title, PAGE_LOAD_SECS) or window_title()
    return True, f"went to {domain} through the search results ({title!r})"


def do_site(tag, name):
    ok, note = do_search(tag, name)
    if not ok:
        return False, note
    title_before = window_title()
    ok, note = do_click(tag + "_link", f"the link to the official {name} website in the search results",
                        "click", max_secs=SETTLE_MAX_SECS)
    if not ok:
        return False, f"searched for {name} but couldn't open its website link"
    title = wait_for_title(lambda t: t != title_before, PAGE_LOAD_SECS)
    if not title:
        return False, f"clicked the {name} link but the page never changed (title {window_title()!r})"
    return True, f"opened the {name} website ({title!r})"


def typed_change(before, after, sy):
    """How many pixels clearly changed in a band of the screen around the box (full width, so the
    text counts even when it starts far to the left of where the box was clicked). A blinking or
    moving cursor is well under TYPED_MIN_PIXELS; a few typed letters are well over."""
    W, H = before.size
    top, bottom = max(0, sy - TYPED_BAND), min(H, sy + TYPED_BAND)
    a = np.asarray(before.crop((0, top, W, bottom)).convert("L"), dtype=np.int16)
    b = np.asarray(after.crop((0, top, W, bottom)).convert("L"), dtype=np.int16)
    return int(np.count_nonzero(np.abs(a - b) > 48))


def type_into_field(tag, target, text):
    """Click a text box, type into it, and check the text actually showed up.
    A click on a text box barely changes the screen (just a cursor), so 'the screen reacted'
    can't tell whether the click landed. Text appearing can. If it didn't, look again more
    carefully and try once more. Returns (ok, note)."""
    for attempt in (1, 2):
        if attempt > 1:
            print("   the text didn't show up there; looking for the box again more carefully", flush=True)
        hit = locate(target, f"{tag}_field{attempt}", passes=3)
        if hit is None:
            continue
        click_and_check(hit, "click", 2)
        time.sleep(0.4)
        before = grab()
        type_text(text)
        time.sleep(0.6)
        score = typed_change(before, grab(), hit[3])
        seen = score >= TYPED_MIN_PIXELS
        print(f"   typed text check: {'YES' if seen else 'no'} ({score} pixels changed near the box)", flush=True)
        if seen:
            return True, "typed" + (f" (on try {attempt})" if attempt > 1 else "")
        if len(text.strip()) <= 3 and score > 0:
            return True, "typed (too short to be sure it showed up)"
    return False, f"typed into {target!r} but the text never showed up on screen"


def do_chat(tag, message):
    ok, note = type_into_field(tag, CHAT_BOX, message)
    if not ok:
        # Don't press Enter: the keystrokes went somewhere we can't see.
        return False, "couldn't get the message into the message box (" + note + ")"
    time.sleep(0.4)
    before = grab()
    pyautogui.press("enter")
    changed, secs, _, _ = wait_for_change(before, REPLY_MAX_SECS, need_whole=True)
    if not changed:
        return False, "typed the message and pressed Enter, but nothing changed on screen"
    return True, f"sent the message; screen settled after {secs:.0f}s"


def do_wait_for(words):
    title = wait_for_title(lambda t: title_has_words(t, words), WAITFOR_SECS)
    if title:
        return True, f"window title shows it ({title!r})"
    return False, (f"waited {WAITFOR_SECS}s but the window title never showed {words!r} "
                   f"(it shows {window_title()!r})")


PHONE = {"on": False, "title": ""}   # "Run on: my phone" (--phone): the steps happen in TwinDesk's phone window


def phone_front():
    """Keep TwinDesk's phone window in front (a popup or a stray click can cover it)."""
    if PHONE["title"] and window_title().strip() == PHONE["title"].strip():
        return
    PHONE["title"] = twindesk.focus_phone()


def phone_open(tag, name):
    """open <app> on the phone: go to the home screen, tap its icon; if it isn't there, swipe up to all apps."""
    twindesk.nav("home")
    hit = locate(f"the {name} app icon", f"{tag}_home", passes=2)
    if hit is None:
        box = twindesk.phone_box()
        if box:   # a swipe up from the bottom of the home screen opens the list of every app
            x = box[0] + box[2] // 2
            pyautogui.moveTo(x, box[1] + int(box[3] * 0.85), duration=0.3)
            pyautogui.dragTo(x, box[1] + int(box[3] * 0.3), duration=0.5, button="left")
            time.sleep(1.2)
        hit = locate(f"the {name} app icon", f"{tag}_apps", passes=3)
    if hit is None:
        return False, f"couldn't find the {name} app on the phone"
    click_and_check(hit, "click", 4)
    time.sleep(2)
    return True, f"opened {name} on the phone"


def run_step(i, step):
    d, w = step["do"], step["what"]
    tag = f"step{i}"
    if d == "unknown":
        return False, f"didn't understand {w!r}"
    if PHONE["on"]:
        phone_front()
        if d == "key" and str(w).lower() in ("back", "home"):
            twindesk.nav(str(w).lower())
            return True, f"pressed {w} on the phone"
        if d == "open":
            return phone_open(tag, w)
        if d == "waitfor":      # the phone window's title is the phone's name, so give the screen time instead
            time.sleep(3)
            return True, "waited 3s"
        if d in ("site", "search", "chat"):
            return False, f"{d!r} steps are for the computer's web browser; on the phone use open, click and type"
    if d == "wait":
        time.sleep(w)
        return True, "waited"
    if d == "waitfor":
        return do_wait_for(w)
    if d == "scroll":
        MW, MH = pyautogui.size()
        pyautogui.moveTo(MW // 2, MH // 2, duration=0.3)
        n = step.get("n", 1)
        pyautogui.scroll(-5 * n if w == "down" else 5 * n)
        time.sleep(0.8)
        return True, f"scrolled {w}"
    if d == "type":
        if step.get("into"):
            ok, note = type_into_field(tag, step["into"], w)
            return ok, (note + f" into {step['into']}") if ok else note
        type_text(w)
        return True, "typed"
    if d == "key":
        before = grab()
        press(w)
        if w in ("enter", "return"):
            changed, secs, _, _ = wait_for_change(before, KEY_SETTLE_SECS, need_whole=True)
            return True, (f"pressed; screen settled after {secs:.0f}s" if changed
                          else "pressed (the screen barely changed)")
        time.sleep(0.8)
        return True, "pressed"
    if d == "search":
        return do_search(tag, w)
    if d == "open":
        return do_open(tag, w)
    if d == "site":
        return do_site(tag, w)
    if d == "chat":
        return do_chat(tag, w)
    return do_click(tag, w, d)


# ---------- cleaning up after a run ----------

KEEP_PICTURES = os.environ.get("OWL_KEEP_PICTURES", "0") == "1"
PICTURE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def delete_pictures(why):
    """Delete the screenshots and 'where it looked' pictures in OUT_DIR (and its subfolders).
    Only image files are touched, so last_plan.json (used by 'do it again') stays."""
    if KEEP_PICTURES:
        return
    folder = os.path.realpath(OUT_DIR)
    if folder in ("/", os.path.realpath(os.path.expanduser("~"))) or not os.path.isdir(folder):
        return      # never sweep the whole home folder by accident
    count, size = 0, 0
    for root, _, files in os.walk(folder):
        for name in files:
            if name.lower().endswith(PICTURE_EXTS):
                path = os.path.join(root, name)
                try:
                    size += os.path.getsize(path)
                    os.remove(path)
                    count += 1
                except OSError:
                    pass
    if count:
        print(f"(deleted {count} picture(s), {size / 1e6:.1f} MB, {why})", flush=True)


def server_urls():
    """Base addresses of the model servers: the step maker, plus any *_URL setting in owl_zoom_click."""
    import owl_zoom_click
    urls = [PLANNER_URL] + [v for k, v in vars(owl_zoom_click).items()
                            if k.upper().endswith("URL") and isinstance(v, str) and v.startswith("http")]
    bases = []
    for u in urls:
        m = re.match(r"(https?://[^/]+)", u)
        if m and m.group(1) not in bases:
            bases.append(m.group(1))
    return bases


def clear_server_cache():
    """Ask each llama-server to drop its cached conversation (the KV cache in its slots), so the
    next run starts fresh. Best effort: servers started with --no-slots, or other kinds of
    servers, just get skipped."""
    cleared = []
    for base in server_urls():
        try:
            r = requests.get(base + "/slots", timeout=2)
            if r.status_code != 200:
                continue
            ids = [sl.get("id", i) for i, sl in enumerate(r.json())]
            for i in ids:
                requests.post(f"{base}/slots/{i}?action=erase", timeout=2)
            cleared.append(f"{base} ({len(ids)} slot{'s' if len(ids) != 1 else ''})")
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            continue
    if cleared:
        print("(cleared the model cache on " + ", ".join(cleared) + ")", flush=True)


def clean_up(ok):
    """After a run: clear the servers' cache. Delete the pictures if the run worked; if it failed,
    keep this run's pictures so you can see where it looked (the next run deletes them)."""
    clear_server_cache()
    if ok:
        delete_pictures("the run worked, so they aren't needed")
    else:
        print(f"(kept this run's pictures in {OUT_DIR} so you can see where it looked; "
              f"the next run deletes them)", flush=True)


# ---------- the step maker (plain language -> steps) ----------

# The brain (Bonsai) writes the plan; the eyes (GUI-Owl) only find things on screen.
BRAIN_URL = os.environ.get("OWL_BRAIN_URL", "http://127.0.0.1:8082/v1/chat/completions")
EYES_URL = "http://127.0.0.1:8081/v1/chat/completions"
PLANNER_URL = os.environ.get("OWL_PLANNER_URL", BRAIN_URL)
PLANNER_NAME = ["the brain"]
AUTOSTART = os.environ.get("OWL_AUTOSTART", "1") != "0"
START_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "start_models.py")


def server_up(url):
    base = re.match(r"(https?://[^/]+)", url).group(1)
    try:
        return requests.get(base + "/health", timeout=2).status_code == 200
    except requests.RequestException:
        return False


def pick_planner():
    """Use the brain (Bonsai, port 8082) to write the plan. If it isn't running, start both
    models with start_models.py (same folder). If that doesn't work, fall back to GUI-Owl
    writing the plan itself, like before. OWL_PLANNER_URL overrides all of this."""
    global PLANNER_URL
    if "OWL_PLANNER_URL" in os.environ:
        PLANNER_NAME[0] = "your OWL_PLANNER_URL"
        return
    if server_up(BRAIN_URL):
        PLANNER_URL, PLANNER_NAME[0] = BRAIN_URL, "Bonsai (the brain)"
        return
    if AUTOSTART and os.path.exists(START_SCRIPT):
        print("(the brain isn't running - starting the models with start_models.py, this takes a minute)",
              flush=True)
        subprocess.run([sys.executable, START_SCRIPT, "brain", "eyes"], timeout=900)
        if server_up(BRAIN_URL):
            PLANNER_URL, PLANNER_NAME[0] = BRAIN_URL, "Bonsai (the brain)"
            return
    print("(the brain isn't running, so GUI-Owl will write the plan itself)", flush=True)
    PLANNER_URL, PLANNER_NAME[0] = EYES_URL, "GUI-Owl (no brain running)"
PLANNER_MODEL = os.environ.get("OWL_PLANNER_MODEL", "")
LAST_PLAN = os.path.join(OUT_DIR, "last_plan.json")
MAX_STEPS = 20

PLANNER_SYSTEM = """You turn a person's request into simple steps for a robot that uses the mouse and keyboard on a computer desktop.
Write ONE step per line and nothing else: no numbers, no explanations.
Only use these step forms:
open <app name>
go to <web address>
go to the <name> website
search <words to search the web for>
click <thing on the screen>
double-click <thing on the screen>
right-click <thing on the screen>
type "<text>" in <the box to type in>
type "<text>"                      (only when the right box is already selected)
press <key or keys>
scroll down
scroll up
wait <seconds>
wait for "<words>"                 (waits until the window title shows these words)
ask claude "<message>"

Rules:
- Use firefox for anything on the internet. Start with: open firefox
- If you know a website's address, use: go to <address>. Go straight to the right page when you know it, for example nba stats is: go to nba.com/stats
- After every go to, add: wait for "<site name>"   so the page is loaded before anything is clicked.
- Type names and words EXACTLY as the person spelled them. Never add accents, never fix their spelling.
- Text the person put in quotes is exact: copy it character for character (same capitals, punctuation
  and spelling) as the text to type or the message to send.
- A message to Claude uses the person's own words. Only change it/its to you/your so it speaks to Claude.
  Never reword it, never add to it, never swap in other words.
- Say where a box or button is, for example: the search box at the top of the page. Never just: the search box
- After typing into a search box, either press enter, or wait 2 and click the matching suggestion.
- Finish the whole job. Do not stop at search results: click the result the person wants.
- End with wait for "<words>" that should be in the window title when the job is done, when you can guess them.
- Describe things to click by what they look like or what they say, for example: click the Sign in button
- press can be one key or a combo, for example: press enter   press ctrl+s
- To talk to Claude, go to claude.ai (not claude.com) and use: ask claude "<message>"   never type plus press enter.
- Only do what the person asked. Never buy, delete, or send anything they did not ask for."""

PHONE_PLANNER_SYSTEM = """You turn a person's request into simple steps for a robot that uses a phone. The phone's screen is shown
in a window on the computer (TwinDesk), so a click is a tap on the phone.
Write ONE step per line and nothing else: no numbers, no explanations.
Only use these step forms:
open <app name>                    (goes to the home screen and taps the app's icon)
click <thing on the phone screen>
type "<text>" in <the box to type in>
type "<text>"                      (only when the right box is already selected)
press enter
press back
press home
scroll down
scroll up
wait <seconds>

Rules:
- Start with: open <the app that does the job>, for example: open Chrome   open Messages   open YouTube
- Type names and words EXACTLY as the person spelled them. Text the person put in quotes is exact.
- Say where things are on the phone screen, for example: click the search bar at the top of the screen
- Describe things to tap by what they look like or what they say, for example: click the Send button
- After opening an app or tapping something that loads a new screen, add: wait 2
- Use the person's own names and words. Never copy words from the examples.
- Finish the whole job.
- Only do what the person asked. Never buy, delete, call or send anything they did not ask for."""

PHONE_PLANNER_EXAMPLES = [
    ("on my phone: search youtube for lofi music",
     "open YouTube\nwait 3\nclick the search icon at the top right of the screen\ntype \"lofi music\"\npress enter\nwait 3"),
    ("on my phone: text Sam saying \"on my way\"",
     "open Messages\nwait 3\nclick the Start chat button at the bottom right of the screen\nwait 2\ntype \"Sam\"\nwait 2\n"
     "click the contact named Sam in the list\nwait 2\nclick the message box at the bottom of the screen\ntype \"on my way\"\n"
     "click the Send button next to the message box"),
    ("on my phone: open chrome and go to weather.com",
     "open Chrome\nwait 3\nclick the address bar at the top of the screen\ntype \"weather.com\"\npress enter\nwait 3"),
    ("on my phone: turn on the flashlight",
     "press home\nwait 1\nscroll down\nwait 1\nclick the Flashlight button in the quick settings panel"),
    ("on my phone: open settings and go to wifi",
     "open Settings\nwait 3\nclick Network and internet\nwait 2\nclick Internet\nwait 2"),
]

PLANNER_EXAMPLES = [
    ("open firefox and check the weather in denver",
     "open firefox\nsearch weather in denver"),
    ("go to youtube and play some lofi music",
     "open firefox\ngo to youtube.com\nwait for \"YouTube\"\n"
     "type \"lofi music\" in the search box at the top of the page\npress enter\nwait 3\n"
     "click the first video in the results"),
    ("look up the eiffel tower on wikipedia",
     "open firefox\ngo to wikipedia.org\nwait for \"Wikipedia\"\n"
     "type \"eiffel tower\" in the search box in the middle of the page\npress enter\n"
     "wait for \"Eiffel Tower\""),
    ("check the broncos schedule on espn",
     "open firefox\ngo to espn.com\nwait for \"ESPN\"\nclick the search icon at the top of the page\n"
     "type \"broncos\"\nwait 2\nclick the Denver Broncos result in the search suggestions\n"
     "wait for \"Broncos\"\nclick the Schedule tab"),
    ("open the claude site and ask it how its doing",
     "open firefox\ngo to claude.ai\nwait for \"Claude\"\nask claude \"How are you doing?\""),
    ("go to claude and ask \"whats the tallest mountain in colorado\"",
     "open firefox\ngo to claude.ai\nwait for \"Claude\"\nask claude \"whats the tallest mountain in colorado\""),
    ("open the terminal and list the files in my home folder",
     "open terminal\ntype \"ls ~\"\npress enter"),
]


THINK = re.compile(r"(?is)<think>.*?(?:</think>|$)")


_LORA_OFF = []


def planner_lora_off():
    """A LoRA on the brain (a chat style, for example) can wreck step writing, so plans are asked for without it.
    llama-server takes a per-request "lora" list; the brain's own setting for everything else stays as it is.
    OWL_PLANNER_LORA=1 keeps the LoRA on for plans too."""
    if os.environ.get("OWL_PLANNER_LORA") == "1":
        return None
    if not _LORA_OFF:
        try:
            base = PLANNER_URL.split("/v1/")[0]
            ads = requests.get(base + "/lora-adapters", timeout=5).json()
            _LORA_OFF.append([{"id": a["id"], "scale": 0.0} for a in ads] if isinstance(ads, list) else [])
        except (requests.RequestException, ValueError, KeyError, TypeError):
            _LORA_OFF.append([])
    return _LORA_OFF[0] or None


def ask_planner(messages, max_tokens=600):
    # Bonsai 27B is a thinking model. Thinking would eat the token budget and its notes would get
    # read as steps, so it's switched off: the plan is short and the examples show the format.
    body = {"messages": messages, "temperature": 0, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False}}
    if PLANNER_MODEL:
        body["model"] = PLANNER_MODEL
    off = planner_lora_off()
    if off:
        body["lora"] = off
    _KIND[0] = "planner"
    try:
        r = requests.post(PLANNER_URL, json=body, timeout=240)   # part of the brain runs on the CPU
    finally:
        _KIND[0] = "vision"
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return THINK.sub("", msg.get("content") or "").strip()   # 'reasoning_content', if any, is ignored


def plan_lines(text):
    """Pull step lines out of the model's reply (drops numbering, bullets, code fences, chatter)."""
    lines = []
    for raw in text.splitlines():
        line = raw.strip().strip("`").strip()
        line = re.sub(r"^(?:step\s*)?\d+\s*[.):-]\s*", "", line, flags=re.I)
        line = re.sub(r"^[-*•]\s*", "", line)
        if not line or line.lower().startswith(("here", "sure", "steps", "plan")):
            continue
        lines.append(line)
    return lines[:MAX_STEPS]


def steps_from_lines(lines):
    """One line = one step (so commas inside typed text stay put)."""
    steps = []
    for line in lines:
        s = parse_step(line)
        if s["do"] == "open":
            s["what"] = ALIASES.get(s["what"].lower(), s["what"])
        steps.append(s)
    return steps


def keep_user_spelling(steps, instruction):
    """The model likes to 'fix' names ('novic' -> 'Nović'). If the person typed no accents,
    type what they typed."""
    if plain(instruction) != instruction:
        return steps            # the person used accents themselves; trust the plan
    low = instruction.lower()
    for s in steps:
        if s["do"] in ("type", "search") and isinstance(s["what"], str):
            p = plain(s["what"])
            if p != s["what"]:
                i = low.find(p.lower())
                fixed = instruction[i:i + len(p)] if i >= 0 else p
                print(f"(using your spelling {fixed!r} instead of the step maker's {s['what']!r})", flush=True)
                s["what"] = fixed
    return steps


# 'ask claude X', 'ask it X', 'tell claude X', or just 'ask X' ('go to claude and ask how its doing').
ASK_PART = re.compile(r"(?i)\b(?:(ask|tell)\s+(?:claude|it|him|her|them)\s+(?:to\s+|that\s+)?|(ask)\s+)(\S.*)$")
STARTS_WITH_COMMAND = re.compile(r"(?i)^\s*" + COMMANDS + r"\b")


def ask_message(instruction):
    """The message the person wants sent to Claude, built from their own words (or None).
    The search ignores anything inside quotes, so 'type "ask me anything"' isn't mistaken for it."""
    m = ASK_PART.search(mask_quotes(instruction))
    if not m:
        return None
    if m.group(2) and not re.search(r"(?i)\b(?:claude|chatgpt|gemini|copilot)\b", mask_quotes(instruction)):
        return None     # 'search how to ask for a raise' isn't a chat
    verb = (m.group(1) or m.group(2)).lower()
    if re.search(r"(?i)\bto\s+$", instruction[:m.start(3)]):
        verb = "tell"       # 'ask it to write a haiku' is a request, not a question: no '?'
    rest = instruction[m.start(3):]
    # Stop at the next step ('ask it X then close firefox'), but keep commas inside the question.
    rest = split_outside_quotes(re.compile(r"(?i)\s*(?:;|,?\s*\b(?:and\s+)?then\b)\s*"), rest)[0]
    pieces = split_outside_quotes(SPLIT, rest)
    keep = [pieces[0]]
    for p in pieces[1:]:
        if STARTS_WITH_COMMAND.match(p):
            break
        keep.append(p)
    words = ", ".join(k.strip() for k in keep if k.strip())
    return make_message(verb, words) if words else None


def fix_chat(steps, instruction):
    """Make the chat message the person's own words. The step maker likes to reword
    ('how its doing' -> 'How is your day going?'), so the message is rebuilt from the instruction
    and replaces whatever the model wrote. If the plan just types the question somewhere, swap in
    the chat step, which clicks the message box first. Also send Claude chats to claude.ai, not claude.com."""
    for s in steps:
        if s["do"] == "search" and re.sub(r"(?i)^https?://(www\.)?", "", s["what"]).rstrip("/") == "claude.com":
            s["what"] = "claude.ai"
    msg = ask_message(instruction)
    if not msg:
        return steps
    chats = [s for s in steps if s["do"] == "chat"]
    if chats:
        if chats[0]["what"] != msg:
            print(f"(sending your words {msg!r} instead of the step maker's {chats[0]['what']!r})", flush=True)
            chats[0]["what"] = msg
        return steps
    # Drop the model's trailing type / press enter / wait steps and add one proper chat step.
    while steps and (steps[-1]["do"] in ("type", "wait") or (steps[-1]["do"] == "key" and steps[-1]["what"] == "enter")):
        steps.pop()
    print(f"(using the chat step to send {msg!r})", flush=True)
    steps.append({"do": "chat", "what": msg})
    return steps


def force_quotes(steps, instruction):
    """Anything the person put in quotes is typed exactly as written. If a type / search / chat step
    has text that's close to a quoted piece but not identical (the model 'fixed' it), use the quote."""
    quotes = quoted_parts(instruction)
    if not quotes:
        return steps
    import difflib
    text_steps = [s for s in steps if s["do"] in ("type", "search", "chat") and isinstance(s["what"], str)]
    unused = list(quotes)
    pending = []
    for s in text_steps:
        if s["what"] in unused:
            unused.remove(s["what"])            # already exact
        else:
            pending.append(s)
    for s in list(pending):
        if not unused:
            break
        score, best = max((difflib.SequenceMatcher(None, s["what"].lower(), q.lower()).ratio(), q) for q in unused)
        if score >= 0.5:
            print(f"(typing your quoted text {best!r} exactly, instead of {s['what']!r})", flush=True)
            s["what"] = best
            unused.remove(best)
            pending.remove(s)
    # Same number left over on both sides: pair them up in order.
    if unused and len(unused) == len(pending):
        for s, q in zip(pending, unused):
            print(f"(typing your quoted text {q!r} exactly, instead of {s['what']!r})", flush=True)
            s["what"] = q
    return steps


def make_plan(instruction):
    """Ask the planner model for steps; repair once if some lines don't fit; fall back to the rules."""
    taught = owl_memory.taught_plan(instruction)
    if taught:
        lines, taught_task = taught
        steps = steps_from_lines(lines)
        if steps and not any(s["do"] == "unknown" for s in steps):
            return force_quotes(steps, instruction), f"the steps you taught for {taught_task!r}"
    lessons = owl_memory.recall(instruction)
    if lessons:
        print(f"(using {len(lessons)} lesson{'s' if len(lessons) != 1 else ''} from past runs)", flush=True)
    messages = [{"role": "system", "content": PLANNER_SYSTEM + owl_memory.lessons_block(lessons)}]
    for ask, answer in PLANNER_EXAMPLES:
        messages += [{"role": "user", "content": ask}, {"role": "assistant", "content": answer}]
    messages.append({"role": "user", "content": instruction})
    try:
        t0 = time.time()
        n0 = _CALLS[0]
        print(f"(asking {PLANNER_NAME[0]} for the steps...)", flush=True)
        reply = ask_planner(messages)
        print(f"(step maker answered in {time.time() - t0:.1f}s{speed_note(n0)})", flush=True)
        steps = steps_from_lines(plan_lines(reply))
        bad = [s["what"] for s in steps if s["do"] == "unknown"]
        if bad or not steps:
            messages += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": "These lines do not use the allowed step forms: "
                          + "; ".join(bad or ["(no steps)"])
                          + "\nWrite the whole plan again using ONLY the allowed step forms, one per line."}]
            t0 = time.time()
            n0 = _CALLS[0]
            reply = ask_planner(messages)
            print(f"(step maker re-answered in {time.time() - t0:.1f}s{speed_note(n0)})", flush=True)
            steps = steps_from_lines(plan_lines(reply))
        if steps and not any(s["do"] == "unknown" for s in steps):
            steps = fix_chat(keep_user_spelling(steps, instruction), instruction)
            return force_quotes(steps, instruction), PLANNER_NAME[0]
        print("(the step maker's plan didn't fit the allowed steps; using the built-in rules instead)", flush=True)
    except requests.RequestException as e:
        print(f"(step maker not reachable at {PLANNER_URL}: {e}; using the built-in rules instead)", flush=True)
    return force_quotes(parse(instruction), instruction), "rules"


def save_plan(instruction, steps, again_of=None):
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(LAST_PLAN, "w") as f:
            json.dump({"instruction": instruction, "steps": steps, "again_of": again_of}, f, indent=2)
    except OSError:
        pass


def load_plan(instruction):
    try:
        with open(LAST_PLAN) as f:
            data = json.load(f)
        if data.get("instruction") == instruction:
            return data["steps"]
    except (OSError, ValueError, KeyError):
        pass
    return None


def speed_test(runs=3):
    """Time a few fixed requests to the step-maker server and print tokens per second."""
    print(f"Speed test against {PLANNER_URL} ({runs} runs)", flush=True)
    msgs = [{"role": "user", "content": "Write the numbers from 1 to 120, separated by spaces. Nothing else."}]
    for i in range(1, runs + 1):
        n0 = _CALLS[0]
        t0 = time.perf_counter()
        try:
            ask_planner(msgs, max_tokens=500)
        except requests.RequestException as e:
            print(f"  can't reach the server: {e}", flush=True)
            return 1
        dt = time.perf_counter() - t0
        if _CALLS[0] > n0:
            r = _LAST
            line = f"  run {i}: {r['out']} tokens in {dt:.2f}s -> {tps_text(r)} generating"
            if r.get("prompt_tps"):
                line += f", {r['prompt_tps']:.0f} tok/s reading the prompt"
            print(line, flush=True)
        else:
            print(f"  run {i}: {dt:.2f}s (the server sent no token counts)", flush=True)
    print_speed(speed_summary())
    return 0


def remember(instruction, source, steps, results, ok):
    """Log this run and turn it into a lesson (Hindsight + lessons.jsonl). Never stops the agent."""
    if os.environ.get("OWL_LEARN", "1") == "0":
        return
    try:
        path = owl_memory.save_run({"kind": "auto", "task": instruction, "ok": ok, "source": source,
                                    "plan": [describe(s) for s in steps], "results": results})
        r = owl_memory.learn_run(path)
        print(f"(saved a lesson from this run{'' if r['hindsight'] else ' locally; Hindsight is off'})", flush=True)
    except Exception as e:   # memory is a bonus, not a reason to fail
        print(f"(couldn't save a lesson: {e})", flush=True)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    if "--speed" in flags:
        pick_planner()
        return speed_test()
    if not args:
        print(__doc__)
        return 1
    instruction = " ".join(args)
    if "--phone" in flags:   # the same words mean different steps on a phone, so they get their own plans and lessons
        global PLANNER_SYSTEM, PLANNER_EXAMPLES
        PHONE["on"] = True
        PLANNER_SYSTEM, PLANNER_EXAMPLES = PHONE_PLANNER_SYSTEM, PHONE_PLANNER_EXAMPLES
        if not instruction.lower().startswith("on my phone"):
            instruction = "on my phone: " + instruction
    steps = load_plan(instruction) if "--use-last-plan" in flags else None
    source = "saved plan"
    if steps is None and AGAIN.match(instruction):
        # "do it again": rerun the last real plan instead of asking the step maker to guess.
        try:
            with open(LAST_PLAN) as f:
                last = json.load(f)
            steps, source = last["steps"], f"last plan: {last.get('again_of') or last.get('instruction')!r}"
            save_plan(instruction, steps, again_of=last.get("again_of") or last.get("instruction"))
        except (OSError, ValueError, KeyError):
            print("(there's no last plan to repeat yet)", flush=True)
    if steps is None:
        if "--rules" in flags:
            steps, source = force_quotes(parse(instruction), instruction), "rules"
        else:
            pick_planner()
            steps, source = make_plan(instruction)
        save_plan(instruction, steps)

    print(f"PLAN (from {source}):", flush=True)
    for i, s in enumerate(steps, 1):
        print(f"  {i}. {describe(s)}", flush=True)
    if any(s["do"] == "unknown" for s in steps):
        print("\nSome steps aren't understood - rephrase them with one of: "
              "open, search / go to, click, double-click, right-click, type, press, scroll, wait, "
              "wait for, ask / tell.", flush=True)
        emit_result({"status": "not_understood", "steps": steps})
        return 1
    if "--plan" in flags:
        if STATS["planner"]:
            print_speed(speed_summary())
        return 0

    os.makedirs(OUT_DIR, exist_ok=True)
    delete_pictures("left over from earlier runs")
    pyautogui.FAILSAFE = True   # slam the mouse into a screen corner to abort
    if "--hide" in flags:
        print("\nMinimizing this window in 2 seconds...", flush=True)
        time.sleep(2)
        desktop.minimize_active()
        time.sleep(1.5)
    if PHONE["on"]:
        try:
            PHONE["title"] = twindesk.focus_phone()
            print(f"Working on the phone, in TwinDesk's window {PHONE['title']!r}", flush=True)
        except RuntimeError as e:
            print("\nCAN'T REACH THE PHONE:", e, flush=True)
            emit_result({"status": "error", "reason": str(e)})
            return 1

    results = []
    for i, s in enumerate(steps, 1):
        print(f"\nSTEP {i}/{len(steps)}: {describe(s)}", flush=True)
        ok, note = run_step(i, s)
        print(("   OK: " if ok else "   FAILED: ") + note, flush=True)
        results.append({"step": i, "do": s["do"], "what": s["what"], "desc": describe(s), "ok": ok, "note": note})
        if not ok:
            print("\nStopping here. Pictures of where it looked are in", OUT_DIR, flush=True)
            remember(instruction, source, steps, results, False)
            clean_up(ok=False)
            emit_result({"status": "failed", "results": results})
            return 2

    print("\nALL STEPS DONE.", flush=True)
    remember(instruction, source, steps, results, True)
    clean_up(ok=True)
    emit_result({"status": "done", "results": results})
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except pyautogui.FailSafeException:
        print("\nABORTED: mouse moved to a screen corner.", flush=True)
        clear_server_cache()
        sys.exit(3)
    except Exception as e:
        print("\nAGENT ERROR:", repr(e), flush=True)
        clear_server_cache()
        emit_result({"status": "error", "reason": repr(e)})
        sys.exit(1)
