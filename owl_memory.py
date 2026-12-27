"""owl_memory.py - teach GUI-Owl by doing a task yourself, log every run, and turn the logs into lessons.

  Teach (manual run)   You do the task by hand while Teacher watches the mouse and keyboard. Each click gets a
                       small picture of where you clicked, and GUI-Owl names what you clicked ("the File menu").
                       The result is a plan in the agent's own step language:  click the File menu / type "x" / press enter
  Automatic runs       owl_agent.py logs every run: the plan, each step's result, and where it failed.
  Lessons              Each log becomes a short lesson. Lessons go to Hindsight (if it's running on :8888, bank
                       "gui-owl") and are always kept in lessons.jsonl. Before planning, the agent:
                         1. reuses the exact steps you taught for the same task, if there are any;
                         2. otherwise reads the most relevant lessons into the step maker's prompt.

Files (OWL_DATA, default ~/.local/share/gui-owl-agent):  runs/<time>-<manual|auto>.json, runs/<time>/click-N.png,
lessons.jsonl, learned.json.
CLI:  python owl_memory.py learn        learn from every run not learned yet
      python owl_memory.py list [words] show lessons (optionally the ones matching some words)
"""
import base64
import io
import json
import os
import re
import subprocess
import sys
import threading
import time

import requests

DATA = os.path.expanduser(os.environ.get("OWL_DATA", "~/.local/share/gui-owl-agent"))
RUNS = os.path.join(DATA, "runs")
LESSONS = os.path.join(DATA, "lessons.jsonl")
LEARNED = os.path.join(DATA, "learned.json")
HINDSIGHT = os.environ.get("HINDSIGHT_URL", "http://127.0.0.1:8888")
BANK = os.environ.get("OWL_HINDSIGHT_BANK", "gui-owl")
EYES_URL = os.environ.get("OWL_EYES_URL", "http://127.0.0.1:8081/v1/chat/completions")
TAUGHT_MATCH = 0.6          # how alike a new task must be to a taught one to reuse its steps
STOP_KEY = "f12"            # pressing F12 ends a teach session
IGNORE_TITLES = ("Automate Anything GUI",)   # clicks on the Automate Anything GUI page itself aren't part of the lesson

WORD = re.compile(r"[a-z0-9]+")
STOPWORDS = {"the", "a", "an", "to", "and", "then", "on", "in", "of", "for", "my", "it", "please", "open"}


def _words(text):
    return {w for w in WORD.findall(str(text).lower()) if w not in STOPWORDS}


def similarity(a, b):
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def _stamp():
    return time.strftime("%Y-%m-%dT%H-%M-%S")


def window_title():
    import desktop
    return desktop.window_title()


# ---------------------------------------------------------------- runs and lessons

def save_run(run):
    """Write a run log; returns its path."""
    os.makedirs(RUNS, exist_ok=True)
    path = os.path.join(RUNS, f"{run.get('id') or _stamp()}-{run['kind']}.json")
    with open(path, "w") as f:
        json.dump(run, f, indent=1)
    return path


def lesson_text(run):
    task = run.get("task", "")
    if run["kind"] == "manual":
        steps = "\n".join(f"{i}. {s}" for i, s in enumerate(run.get("steps", []), 1))
        return (f"A person showed by hand how to do the task: {task!r}"
                f"{' (took %ds)' % run['seconds'] if run.get('seconds') else ''}"
                f"{' in ' + run['app'] if run.get('app') else ''}.\nSteps that worked (use these steps for this task):\n{steps}")[:1800]
    lines = [f"Task {task!r} {'WORKED' if run.get('ok') else 'FAILED'} (plan from {run.get('source', '?')})."]
    for r in run.get("results", []):
        lines.append(f"{r['step']}. {r.get('desc') or r.get('what')} -> {'ok' if r['ok'] else 'FAILED: ' + str(r.get('note', ''))[:160]}")
    if not run.get("ok") and run.get("results"):
        bad = run["results"][-1]
        lines.append(f"Next time, do step {bad['step']} differently (it failed: {str(bad.get('note', ''))[:120]}).")
    return "\n".join(lines)[:1800]


def _learned():
    try:
        with open(LEARNED) as f:
            return set(json.load(f))
    except (OSError, ValueError):
        return set()


def _mark_learned(name):
    s = _learned()
    s.add(name)
    os.makedirs(DATA, exist_ok=True)
    with open(LEARNED, "w") as f:
        json.dump(sorted(s), f, indent=1)


def save_lesson(run, text, source):
    """Keep the lesson locally and send it to Hindsight. Returns True if Hindsight took it."""
    os.makedirs(DATA, exist_ok=True)
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "task": run.get("task", ""), "kind": run["kind"],
           "ok": bool(run.get("ok", True)), "steps": run.get("steps") if run["kind"] == "manual" else None,
           "text": text, "source": os.path.basename(source)}
    with open(LESSONS, "a") as f:
        f.write(json.dumps(rec) + "\n")
    try:
        r = requests.post(f"{HINDSIGHT}/v1/default/banks/{BANK}/memories", timeout=5, json={
            "async": True, "items": [{
                "content": text, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "context": ("a person showed how to do this desktop task by hand (trust these steps)" if run["kind"] == "manual"
                            else "outcome of an automated desktop task run"),
                "tags": [run["kind"], "success" if rec["ok"] else "failure"] + ([f"app:{run['app']}"] if run.get("app") else []),
            }]})
        return r.ok
    except requests.RequestException:
        return False


def learn_run(path):
    with open(path) as f:
        run = json.load(f)
    text = lesson_text(run)
    ok = save_lesson(run, text, path)
    _mark_learned(os.path.basename(path))
    return {"run": os.path.basename(path), "kind": run["kind"], "ok": run.get("ok", True), "hindsight": ok, "text": text}


def learn_all():
    """Turn every run log that hasn't been learned yet into a lesson."""
    if not os.path.isdir(RUNS):
        return []
    done = _learned()
    return [learn_run(os.path.join(RUNS, f)) for f in sorted(os.listdir(RUNS)) if f.endswith(".json") and f not in done]


def list_lessons(words="", limit=60):
    try:
        with open(LESSONS) as f:
            rows = [json.loads(l) for l in f if l.strip()]
    except OSError:
        return []
    if words:
        rows = [r for r in rows if similarity(words, r["task"] + " " + r["text"]) > 0 or words.lower() in r["text"].lower()]
    return rows[::-1][:limit]


def taught_plan(task):
    """Steps you taught for this task (or one worded almost the same), newest first. None if there aren't any."""
    best, score = None, 0.0
    for r in list_lessons(limit=10_000):
        if r["kind"] == "manual" and r.get("steps"):
            s = similarity(task, r["task"])
            if s > score:
                best, score = r, s
    return (best["steps"], best["task"]) if best and score >= TAUGHT_MATCH else None


# ---------------------------------------------------------------- lessons for the EYES (GUI-Owl)
# The brain gets lessons in its prompt (recall below). The eyes learn where things are: every click the
# eyes make is saved with the app, the target and the spot, and whether the screen reacted. Next time the
# same target is wanted in the same app, the agent looks at the taught spot first (see owl_agent.locate).
EYES_LESSONS = os.path.join(DATA, "eyes_lessons.jsonl")


def _app_of(title):
    """'Inbox - Gmail - Mozilla Firefox' -> 'mozilla firefox' (the app is the last part of a window title)."""
    parts = [p.strip() for p in re.split(r" [-—–|] ", title or "") if p.strip()]
    return (parts[-1] if parts else "").lower()


def eyes_save(title, target, x, y, ok):
    """Remember where the eyes clicked for `target` (x, y in 0..1 of the screen) and whether it worked."""
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "app": _app_of(title), "title": title or "",
           "target": (target or "").strip().lower(), "x": round(x, 4), "y": round(y, 4), "ok": bool(ok)}
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(EYES_LESSONS, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass
    text = (f"The eyes looked for {target!r} in {rec['app'] or 'the screen'} (window {title!r}) and clicked at about "
            f"({round(x * 1000)}, {round(y * 1000)}) of 1000: {'it WORKED, the screen reacted' if ok else 'it FAILED, nothing happened'}.")
    try:
        requests.post(f"{HINDSIGHT}/v1/default/banks/{BANK}/memories", timeout=3, json={"async": True, "items": [{
            "content": text, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "context": "where a button or field was on screen, learned by the eyes (GUI-Owl) during a run",
            "tags": ["eyes", "success" if ok else "failure"] + ([f"app:{rec['app']}"] if rec["app"] else [])}]})
    except requests.RequestException:
        pass


def eyes_recall(title, target):
    """The taught spot (x, y in 0..1) for `target` in this app, or None. Only spots whose latest click worked."""
    app, tgt = _app_of(title), (target or "").strip().lower()
    try:
        with open(EYES_LESSONS) as f:
            recs = [json.loads(l) for l in f if l.strip()]
    except (OSError, ValueError):
        return None
    same = [r for r in recs if r.get("app") == app and r.get("target") == tgt]
    if not same:
        return None
    best = max(same, key=lambda r: (similarity(title or "", r.get("title", "")), r["at"]))   # closest page, then newest
    latest_here = [r for r in same if r.get("title") == best.get("title")][-1]
    return (best["x"], best["y"]) if latest_here["ok"] else None


def recall(task, limit=4):
    """The most relevant lessons for a task, as short texts. Hindsight first, then the local file."""
    try:
        r = requests.post(f"{HINDSIGHT}/v1/default/banks/{BANK}/memories/recall", timeout=4, json={
            "query": f"How to do this on the desktop: {task}. What worked, what failed and why?", "budget": "low", "max_tokens": 500})
        if r.ok:
            out = [str(x.get("text", ""))[:300] for x in r.json().get("results", []) if x.get("text")]
            if out:
                return out[:limit]
    except requests.RequestException:
        pass
    scored = sorted(((similarity(task, l["task"]), l) for l in list_lessons(limit=10_000)), key=lambda x: -x[0])
    return [l["text"][:300] for s, l in scored[:limit] if s > 0.2]


def lessons_block(lessons):
    return ("\n\nLESSONS FROM PAST RUNS (follow them):\n" + "\n".join(f"- {l}" for l in lessons)) if lessons else ""


# ---------------------------------------------------------------- teaching by hand

def name_clicked(png_bytes):
    """Ask GUI-Owl what was clicked (the red circle in the picture). None if the eyes aren't running."""
    try:
        r = requests.post(EYES_URL, timeout=90, json={"temperature": 0, "max_tokens": 24, "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png_bytes).decode()}},
            {"type": "text", "text": "A person clicked the spot inside the red circle. Name the thing they clicked in a few words, "
                                     "the way you'd tell someone what to click, like: the File menu, the Save button, the search box, "
                                     "the Firefox icon. Reply with only the name."}]}]})
        r.raise_for_status()
        name = r.json()["choices"][0]["message"]["content"].strip().strip(".\"'")
        name = re.sub(r"(?i)^(click(ed)?( on)?|it'?s|this is)\s+", "", name)
        return name if 1 < len(name) < 80 else None
    except (requests.RequestException, KeyError, ValueError):
        return None


class Teacher:
    """Watches your mouse and keyboard until stop() (or F12) and turns it into agent steps."""

    def __init__(self, task):
        from pynput import keyboard, mouse   # only needed while teaching
        import mss
        self.task, self.id = task.strip(), _stamp()
        self.dir = os.path.join(RUNS, self.id)
        os.makedirs(self.dir, exist_ok=True)
        self.events, self.typed, self.mods = [], "", set()
        self.t0, self.active, self.lock = time.time(), True, threading.Lock()
        self._sct = mss.mss()
        self._kb, self._ms = keyboard, mouse
        self.ml = mouse.Listener(on_click=self._click, on_scroll=self._scroll)
        self.kl = keyboard.Listener(on_press=self._press, on_release=self._release)
        self.ml.start()
        self.kl.start()

    # -- raw events
    def _flush_typing(self):
        if self.typed:
            self.events.append({"act": "type", "text": self.typed, "t": time.time() - self.t0})
            self.typed = ""

    def _click(self, x, y, button, pressed):
        if not pressed or not self.active:
            return
        title = window_title()
        if any(t in title for t in IGNORE_TITLES):
            return
        kind = {"left": "click", "right": "right-click"}.get(button.name, "click")
        with self.lock:
            self._flush_typing()
            prev = self.events[-1] if self.events else None
            now = time.time() - self.t0
            if (prev and kind == "click" and prev["act"] == "click" and now - prev["t"] < 0.45
                    and abs(prev["x"] - x) < 8 and abs(prev["y"] - y) < 8):
                prev["act"] = "double-click"
                return
            n = sum(1 for e in self.events if "pic" in e) + 1
            pic = os.path.join(self.dir, f"click-{n}.png")
            try:
                from PIL import Image, ImageDraw
                shot = self._sct.grab(self._sct.monitors[0])
                img = Image.frombytes("RGB", shot.size, shot.rgb)
                ox, oy = self._sct.monitors[0]["left"], self._sct.monitors[0]["top"]
                px, py = x - ox, y - oy
                box = (max(0, px - 220), max(0, py - 140), min(img.width, px + 220), min(img.height, py + 140))
                crop = img.crop(box)
                d = ImageDraw.Draw(crop)
                cx, cy = px - box[0], py - box[1]
                d.ellipse((cx - 14, cy - 14, cx + 14, cy + 14), outline=(255, 0, 0), width=3)
                crop.save(pic)
            except Exception:
                pic = None
            self.events.append({"act": kind, "x": x, "y": y, "title": title, "t": now, "pic": pic})

    def _scroll(self, x, y, dx, dy):
        if not self.active:
            return
        with self.lock:
            self._flush_typing()
            d = "down" if dy < 0 else "up"
            prev = self.events[-1] if self.events else None
            if prev and prev["act"] == "scroll" and prev["dir"] == d:
                prev["n"] += 1
            else:
                self.events.append({"act": "scroll", "dir": d, "n": 1, "t": time.time() - self.t0})

    def _keyname(self, key):
        if hasattr(key, "char") and key.char:
            return key.char
        return str(getattr(key, "name", key)).replace("_l", "").replace("_r", "").replace("_gr", "")

    def _press(self, key):
        if not self.active:
            return
        name = self._keyname(key)
        if name in ("ctrl", "alt", "shift", "cmd"):
            self.mods.add(name)
            return
        if name == STOP_KEY:
            threading.Thread(target=self.stop, daemon=True).start()
            return
        with self.lock:
            combo = [{"cmd": "command"}.get(m, m) for m in ("ctrl", "alt", "cmd") if m in self.mods]
            if combo:
                self._flush_typing()
                self.events.append({"act": "press", "keys": "+".join(combo + [name.lower()]), "t": time.time() - self.t0})
            elif len(name) == 1:
                self.typed += name
            elif name == "space":
                self.typed += " "
            elif name == "backspace":
                self.typed = self.typed[:-1]
            else:
                self._flush_typing()
                self.events.append({"act": "press", "keys": {"page_down": "pagedown", "page_up": "pageup"}.get(name, name), "t": time.time() - self.t0})

    def _release(self, key):
        self.mods.discard(self._keyname(key))

    def seen(self):
        """What it has seen so far, in plain words (for the live view)."""
        with self.lock:
            out = []
            for e in self.events:
                if e["act"] == "type":
                    out.append(f'typed "{e["text"]}"')
                elif e["act"] == "press":
                    out.append(f"pressed {e['keys']}")
                elif e["act"] == "scroll":
                    out.append(f"scrolled {e['dir']} x{e['n']}")
                else:
                    out.append(f"{e['act']} at ({e['x']}, {e['y']})" + (f" in {e['title'][:40]}" if e.get("title") else ""))
            return out + ([f'typing "{self.typed}"'] if self.typed else [])

    def stop(self, discard=False):
        """Stop watching, name every click with GUI-Owl, save the run and its lesson. Returns the run."""
        if not self.active:
            return getattr(self, "result", None)
        self.active = False
        self.ml.stop()
        self.kl.stop()
        with self.lock:
            self._flush_typing()
        if discard:
            self.result = None
            return None
        steps, apps = [], []
        for e in self.events:
            if e["act"] == "type":
                steps.append(f'type "{e["text"]}"')
            elif e["act"] == "press":
                steps.append(f"press {e['keys']}")
            elif e["act"] == "scroll":
                steps.append(f"scroll {e['dir']} {e['n']}")
            else:
                name = None
                if e.get("pic"):
                    with open(e["pic"], "rb") as f:
                        name = name_clicked(f.read())
                e["name"] = name
                steps.append(f"{e['act']} {name}" if name else f"{e['act']} the spot at ({e['x']}, {e['y']})")
            if e.get("title"):
                apps.append(e["title"].split(" - ")[-1].split(" — ")[-1])
        if not steps:
            self.result = None
            return None
        run = {"id": self.id, "kind": "manual", "task": self.task, "ok": True, "seconds": round(time.time() - self.t0),
               "app": max(set(apps), key=apps.count) if apps else "", "steps": steps, "events": self.events}
        path = save_run(run)
        self.result = {**run, **learn_run(path)}
        return self.result


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "learn":
        for r in learn_all():
            print(f"{r['kind']:6} {'ok  ' if r['ok'] else 'FAIL'} {r['run']}  -> hindsight {'ok' if r['hindsight'] else 'off (kept locally)'}")
    elif cmd == "list":
        for l in list_lessons(" ".join(sys.argv[2:])):
            print(f"\n[{l['at']}] {l['kind']} {'success' if l['ok'] else 'failure'}\n{l['text']}")
    else:
        print(__doc__)
