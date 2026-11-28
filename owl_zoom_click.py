#!/usr/bin/env python3
"""
owl_zoom_click.py - find something on screen with GUI-Owl and click it, using zoom passes.

How it works:
  pass 1: full screenshot      -> GUI-Owl gives a rough point
  pass 2: crop around it, enlarged -> GUI-Owl gives a precise point
  pass 3 (optional): smaller crop  -> even more precise
  Stops early once two passes agree within AGREE_PX pixels.

GUI-Owl (Qwen3-VL based) answers on a 0-1000 grid relative to the image it was shown,
so every pass converts that back into real screen pixels.

Usage (dry run by default - it only saves a picture of where it WOULD click):
  python owl_zoom_click.py "the Firefox icon on the desktop"
  python owl_zoom_click.py "the Firefox icon on the desktop" --act --double
  python owl_zoom_click.py "the search box" --act --passes 3 --hide

Flags:
  --act       actually move the mouse and click
  --double    double-click     --right   right-click
  --passes N  1, 2 (default) or 3
  --hide      minimize the active window (this terminal) before looking
"""
import base64
import io
import json
import math
import os
import re
import sys
import time

import mss
import numpy as np
import pyautogui
import requests
from PIL import Image, ImageDraw

URL = "http://127.0.0.1:8081/v1/chat/completions"
OUT_DIR = os.path.expanduser("~/owl_zoom_debug")

ZOOM_FRACS = [0.35, 0.15]   # crop size for pass 2 and pass 3, as a fraction of the screen
UPSCALE_TO = 1280           # enlarge each crop so its long edge is about this many pixels
AGREE_PX = 10               # two passes this close together = done
CHANGE_THRESHOLD = 0.4      # screen-change score that counts as "the click did something"

pyautogui.FAILSAFE = True


def grab():
    with mss.MSS() as sct:
        s = sct.grab(sct.monitors[1])
    return Image.frombytes("RGB", s.size, s.bgra, "raw", "BGRX")


def to_png_b64(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def ask_point(img, target):
    """Ask GUI-Owl where `target` is in `img`. Returns (x, y) in 0..1 of img, or None."""
    t0 = time.time()
    r = requests.post(URL, json={
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + to_png_b64(img)}},
            {"type": "text", "text": f"Find this on the screen: {target}. "
                                     "Reply with only the click point as (x, y)."},
        ]}],
        "temperature": 0,
        "max_tokens": 40,
    }, timeout=300)
    r.raise_for_status()
    reply = r.json()["choices"][0]["message"]["content"].strip()
    secs = time.time() - t0
    nums = re.findall(r"\d+\.?\d*", reply)
    if len(nums) < 2:
        return None, reply, secs
    x, y = float(nums[0]), float(nums[1])
    if not (0 <= x <= 1000 and 0 <= y <= 1000):
        return None, reply, secs
    return (x / 1000, y / 1000), reply, secs


def crop_around(screen, px, py, frac):
    """Crop a box of `frac` of the screen centered on (px, py), kept inside the screen."""
    W, H = screen.size
    cw, ch = max(64, round(W * frac)), max(64, round(H * frac))
    left = min(max(px - cw // 2, 0), W - cw)
    top = min(max(py - ch // 2, 0), H - ch)
    crop = screen.crop((left, top, left + cw, top + ch))
    scale = UPSCALE_TO / max(cw, ch)
    if scale > 1:
        crop = crop.resize((round(cw * scale), round(ch * scale)), Image.LANCZOS)
    return crop, left, top, cw, ch


def screen_change(before, after):
    a = np.asarray(before.convert("L").resize((480, 270)), dtype=np.int16)
    b = np.asarray(after.convert("L").resize((480, 270)), dtype=np.int16)
    return float(np.mean(np.abs(a - b)))


def finish(result, code=0):
    print("RESULT " + json.dumps(result), flush=True)
    sys.exit(code)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    if not args:
        print(__doc__)
        return 1
    target = " ".join(args)
    act = "--act" in flags
    kind = "double" if "--double" in flags else ("right" if "--right" in flags else "click")
    passes = 2
    if "--passes" in sys.argv:
        i = sys.argv.index("--passes")
        passes = max(1, min(3, int(sys.argv[i + 1])))
        if sys.argv[i + 1] in args:
            args.remove(sys.argv[i + 1])
            target = " ".join(args)

    if "--hide" in flags:
        print("Minimizing this window in 2 seconds...", flush=True)
        time.sleep(2)
        os.system("xdotool getactivewindow windowminimize")
        time.sleep(1.5)

    os.makedirs(OUT_DIR, exist_ok=True)
    screen = grab()
    W, H = screen.size
    print(f"Target: {target!r} | screen {W}x{H} | passes {passes}", flush=True)

    # Pass 1: whole screen
    pt, reply, secs = ask_point(screen, target)
    print(f"pass 1 (full screen): reply {reply!r} ({secs:.1f}s)", flush=True)
    if pt is None:
        finish({"status": "not_found", "target": target, "reply": reply}, 1)
    px, py = round(pt[0] * (W - 1)), round(pt[1] * (H - 1))
    points = [(px, py)]

    # Zoom passes
    for n, frac in enumerate(ZOOM_FRACS[:passes - 1], start=2):
        crop, left, top, cw, ch = crop_around(screen, px, py, frac)
        crop.save(os.path.join(OUT_DIR, f"pass{n}_crop.png"))
        pt, reply, secs = ask_point(crop, target)
        if pt is None:
            print(f"pass {n} (crop {cw}x{ch}): no usable point ({reply!r}); keeping pass {n - 1}", flush=True)
            break
        nx = left + round(pt[0] * (cw - 1))
        ny = top + round(pt[1] * (ch - 1))
        moved = math.dist((nx, ny), (px, py))
        print(f"pass {n} (crop {cw}x{ch}): ({px},{py}) -> ({nx},{ny}), moved {moved:.0f}px ({secs:.1f}s)", flush=True)
        if moved > max(cw, ch) * 0.45:
            print(f"   pass {n} jumped to the edge of its crop - probably lost the target; keeping pass {n - 1}", flush=True)
            break
        px, py = nx, ny
        points.append((px, py))
        if moved <= AGREE_PX:
            print("   passes agree, stopping early", flush=True)
            break

    # Debug picture: grey = earlier passes, red = final
    mark = screen.copy()
    d = ImageDraw.Draw(mark)
    for (x, y) in points[:-1]:
        d.ellipse((x - 10, y - 10, x + 10, y + 10), outline=(160, 160, 160), width=3)
    d.ellipse((px - 14, py - 14, px + 14, py + 14), outline=(255, 0, 0), width=4)
    d.line((px - 24, py, px + 24, py), fill=(255, 0, 0), width=2)
    d.line((px, py - 24, px, py + 24), fill=(255, 0, 0), width=2)
    picture = os.path.join(OUT_DIR, "target.png")
    mark.save(picture)

    # Screenshot pixels -> mouse coordinates (they differ when display scaling is on)
    MW, MH = pyautogui.size()
    mx, my = round(px * MW / W), round(py * MH / H)
    if (MW, MH) != (W, H):
        print(f"NOTE: screenshot {W}x{H}, mouse space {MW}x{MH}; scaled to ({mx},{my})", flush=True)

    print(f"FINAL: ({px},{py}) | picture: {picture}", flush=True)
    if not act:
        finish({"status": "dry_run", "target": target, "click": [mx, my], "passes": points, "picture": picture})

    pyautogui.moveTo(mx, my, duration=0.6, tween=pyautogui.easeInOutQuad)
    time.sleep(0.3)
    if kind == "double":
        pyautogui.doubleClick(mx, my, interval=0.15)
    elif kind == "right":
        pyautogui.rightClick(mx, my)
    else:
        pyautogui.click(mx, my)
    time.sleep(3.0 if kind == "double" else 1.5)

    change = screen_change(screen, grab())
    changed = change > CHANGE_THRESHOLD
    print(("VERIFIED: screen changed" if changed else "WARNING: screen did not visibly change")
          + f" (score {change:.2f})", flush=True)
    finish({"status": "clicked" if changed else "clicked_no_change", "target": target, "action": kind,
            "click": [mx, my], "passes": points, "change_score": round(change, 2), "picture": picture},
           0 if changed else 2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except requests.RequestException as e:
        finish({"status": "error", "reason": f"GUI-Owl server not reachable on 8081: {e}"}, 1)
