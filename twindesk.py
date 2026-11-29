"""twindesk.py - Automate Anything + TwinDesk, on Windows, macOS and Linux.

TwinDesk (https://github.com/InukaAsith/TwinDesk, free, GPL-3.0) is a separate app that joins your computer and
your phone into one desk: your phone's screen shows in a window on the computer (and you can drive it with the
mouse and keyboard), and your computer's screen shows on your phone (TwinDesk app, or any browser at
twindesk.local). Automate Anything uses it for three things:

  watch it work     open the TwinDesk app on your phone and look at your computer while a task runs
  work your phone   "Run on: my phone" puts TwinDesk's phone window in front and does the task in it
                    (a click is a tap, the wheel scrolls, middle click is Home, right click is Back)
  results to phone  the last screenshot and a summary go to your phone (TwinDesk's Local API)

  status()                  what's installed / running / connected, and the phone window
  install(progress)         download TwinDesk for this system (Linux AppImage, Windows portable .exe, macOS .dmg)
  launch()                  start TwinDesk
  phone_window()            TwinDesk's phone screen window: {"id", "title"} or None
  focus_phone()             bring that window to the front and make it big; returns its title or raises
  nav(key)                  back / home on the phone window
  send_files(paths), clipboard(text)   through TwinDesk's Local API (General > Local API must be on)

Settings (environment): TWINDESK_APP (path to the app), TWINDESK_PHONE_WINDOW (part of the phone window's title,
when it isn't found by itself), TWINDESK_API_FILE (another local-api.json).
"""
import glob
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request

SYSTEM = platform.system()
IS_WIN, IS_MAC, IS_LINUX = SYSTEM == "Windows", SYSTEM == "Darwin", SYSTEM == "Linux"
REPO = "InukaAsith/TwinDesk"
HOME = os.path.expanduser("~")
OWN_DIR = os.path.join(os.environ.get("LOCALAPPDATA", HOME), "AutomateAnything", "twindesk") if IS_WIN \
    else os.path.join(HOME, ".local", "share", "automate-anything", "twindesk")
# Windows of TwinDesk that are not a phone screen.
NOT_PHONE = ("twindesk", "phone sound", "phone microphone", "camera", "hud", "monitor", "drop", "deck", "")


# ---------- the app itself ----------

def find_app():
    """Path of the installed TwinDesk (an .AppImage, .exe or .app), or None."""
    if os.environ.get("TWINDESK_APP") and os.path.exists(os.environ["TWINDESK_APP"]):
        return os.environ["TWINDESK_APP"]
    if IS_WIN:
        la, pf = os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", r"C:\Program Files")
        spots = [os.path.join(la, "Programs", "TwinDesk", "TwinDesk.exe"), os.path.join(pf, "TwinDesk", "TwinDesk.exe")]
        spots += sorted(glob.glob(os.path.join(OWN_DIR, "TwinDesk*.exe")), reverse=True)
    elif IS_MAC:
        spots = ["/Applications/TwinDesk.app", os.path.join(HOME, "Applications", "TwinDesk.app")]
    else:
        spots = [shutil.which("twindesk") or "", "/opt/TwinDesk/twindesk", "/usr/bin/twindesk"]
        for d in (OWN_DIR, os.path.join(HOME, "Applications"), os.path.join(HOME, "Downloads")):
            spots += sorted(glob.glob(os.path.join(d, "TwinDesk*.AppImage")), reverse=True)
    for p in spots:
        if p and os.path.exists(p):
            return p
    return None


def _pids():
    """Process ids of a running TwinDesk (not this script)."""
    me = os.getpid()
    try:
        if IS_WIN:
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return [int(r.split('","')[1]) for r in out.splitlines() if r.lower().startswith('"twindesk')]
        out = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True, timeout=10).stdout
        pids = []
        for row in out.splitlines():
            pid, _, comm = row.strip().partition(" ")
            if "twindesk" in comm.lower() and int(pid) != me:
                pids.append(int(pid))
        return pids
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return []


def running():
    return bool(_pids())


def launch():
    """Start TwinDesk. Returns True if it was started (or was already running)."""
    if running():
        return True
    app = find_app()
    if not app:
        return False
    if IS_MAC:
        return subprocess.run(["open", app], timeout=20).returncode == 0
    kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if IS_WIN:
        kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kw["start_new_session"] = True
    subprocess.Popen([app], **kw)
    return True


def _asset_name(names):
    """The right download for this computer from the release's file names."""
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if IS_WIN:
        want = [n for n in names if n.startswith("TwinDesk-Portable-") and n.endswith(".exe") and "FullKVM" not in n]
        pick = [n for n in want if ("arm64" in n) == arm]
    elif IS_MAC:
        want = [n for n in names if n.endswith(".dmg")]
        pick = [n for n in want if ("arm64" in n) == arm]
    else:
        pick = [n for n in names if n.endswith("x86_64.AppImage") and "FullKVM" not in n]
    return pick[0] if pick else None


DOWNLOAD = {"state": "", "done": 0, "total": 0, "file": "", "error": ""}


def install(progress=None):
    """Download TwinDesk's latest release for this computer into OWN_DIR. On macOS the .dmg opens so you can
    drag TwinDesk to Applications. Returns the downloaded path."""
    DOWNLOAD.update(state="looking", done=0, total=0, error="")
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": "automate-anything"})
        rel = json.load(urllib.request.urlopen(req, timeout=30))
        assets = {a["name"]: a for a in rel.get("assets", [])}
        name = _asset_name(list(assets))
        if not name:
            raise RuntimeError(f"no TwinDesk download for {SYSTEM} {platform.machine()} in {rel.get('tag_name')}")
        a = assets[name]
        os.makedirs(OWN_DIR, exist_ok=True)
        dest = os.path.join(OWN_DIR, name)
        DOWNLOAD.update(state="downloading", total=a.get("size", 0), file=name)
        with urllib.request.urlopen(urllib.request.Request(a["browser_download_url"], headers={"User-Agent": "automate-anything"}),
                                    timeout=60) as r, open(dest + ".part", "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                DOWNLOAD["done"] += len(chunk)
                if progress:
                    progress(DOWNLOAD["done"], DOWNLOAD["total"])
        os.replace(dest + ".part", dest)
        if not IS_WIN and not IS_MAC:
            os.chmod(dest, 0o755)
        if IS_MAC:
            subprocess.run(["open", dest], timeout=30)   # Finder shows it: drag TwinDesk to Applications
        DOWNLOAD.update(state="done")
        return dest
    except Exception as e:
        DOWNLOAD.update(state="failed", error=str(e))
        raise


# ---------- TwinDesk's Local API (General > Local API) ----------

def api_file():
    if os.environ.get("TWINDESK_API_FILE"):
        return os.environ["TWINDESK_API_FILE"]
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming")
    elif IS_MAC:
        base = os.path.join(HOME, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config")
    return os.path.join(base, "MacShare", "local-api.json")   # TwinDesk's own folder is still called MacShare


def call(method, route, body=None, timeout=15):
    """One Local API call. The port and key change each time TwinDesk starts, so the file is read every time."""
    with open(api_file()) as f:
        conf = json.load(f)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{conf['port']}/v1/{route}", data=data, method=method,
                                 headers={"Authorization": f"Bearer {conf['key']}", **({"Content-Type": "application/json"} if data else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def api_status():
    try:
        return call("GET", "status", timeout=4)
    except Exception:
        return None


def send_files(paths):
    return call("POST", "send", {"paths": [os.path.abspath(p) for p in paths]}, timeout=60)


def clipboard(text):
    return call("POST", "clipboard", {"text": str(text)[:200000]})


# ---------- the phone window on this computer ----------

def _windows():
    """[(id, title)] of TwinDesk's windows."""
    pids = _pids()
    if not pids:
        return []
    out = []
    try:
        if IS_LINUX:
            if not shutil.which("xdotool"):
                return []
            ids = set()
            for pid in pids:
                r = subprocess.run(["xdotool", "search", "--onlyvisible", "--pid", str(pid)], capture_output=True, text=True, timeout=5)
                ids.update(r.stdout.split())
            for wid in sorted(ids):
                t = subprocess.run(["xdotool", "getwindowname", wid], capture_output=True, text=True, timeout=5).stdout.strip()
                out.append((wid, t))
        elif IS_WIN:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            want = set(pids)

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def each(hwnd, _):
                if u.IsWindowVisible(hwnd):
                    pid = wintypes.DWORD()
                    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value in want:
                        n = u.GetWindowTextLengthW(hwnd)
                        buf = ctypes.create_unicode_buffer(n + 1)
                        u.GetWindowTextW(hwnd, buf, n + 1)
                        out.append((hwnd, buf.value))
                return True
            u.EnumWindows(each, 0)
        elif IS_MAC:
            r = subprocess.run(["osascript", "-e", 'tell application "System Events" to get name of every window of process "TwinDesk"'],
                               capture_output=True, text=True, timeout=5)
            out = [(t.strip(), t.strip()) for t in r.stdout.split(",") if t.strip()]
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def phone_window():
    """TwinDesk's phone screen window ({"id", "title"}), or None if it isn't open."""
    want = os.environ.get("TWINDESK_PHONE_WINDOW", "").strip().lower()
    for wid, title in _windows():
        t = title.strip().lower()
        if want:
            if want in t:
                return {"id": wid, "title": title}
        elif t not in NOT_PHONE and not t.endswith("camera") and not t.startswith("twindesk"):
            return {"id": wid, "title": title}
    return None


def focus_phone(maximize=True):
    """Put the phone window in front (and make it big, so things on the phone are easy to hit)."""
    w = phone_window()
    if not w:
        raise RuntimeError("TwinDesk's phone window isn't open. In TwinDesk, open your phone's screen "
                           "(Phone > Screen), then try again." if running() else
                           "TwinDesk isn't running. Start it, connect your phone, and open the phone's screen.")
    wid = w["id"]
    if IS_LINUX:
        subprocess.run(["xdotool", "windowactivate", "--sync", str(wid)], timeout=5, capture_output=True)
        if maximize:
            r = subprocess.run(["xdotool", "windowstate", "--add", "MAXIMIZED_VERT,MAXIMIZED_HORZ", str(wid)], timeout=5, capture_output=True)
            if r.returncode != 0 and shutil.which("wmctrl"):
                subprocess.run(["wmctrl", "-ir", str(wid), "-b", "add,maximized_vert,maximized_horz"], timeout=5)
    elif IS_WIN:
        import ctypes
        u = ctypes.windll.user32
        u.ShowWindow(wid, 3 if maximize else 9)       # SW_MAXIMIZE / SW_RESTORE
        u.keybd_event(0x12, 0, 0, 0)                  # a tap of Alt lets this process move the focus
        u.keybd_event(0x12, 0, 2, 0)
        u.SetForegroundWindow(wid)
    elif IS_MAC:
        title = w["title"].replace('"', '\\"')
        subprocess.run(["osascript", "-e", 'tell application "TwinDesk" to activate', "-e",
                        f'tell application "System Events" to perform action "AXRaise" of (first window of process "TwinDesk" whose name is "{title}")'],
                       timeout=5, capture_output=True)
    time.sleep(0.8)
    return w["title"]


def phone_box():
    """(left, top, width, height) of the phone window on the screen, or None."""
    w = phone_window()
    if not w:
        return None
    try:
        if IS_LINUX:
            r = subprocess.run(["xdotool", "getwindowgeometry", "--shell", str(w["id"])], capture_output=True, text=True, timeout=5).stdout
            g = dict(line.split("=", 1) for line in r.split() if "=" in line)
            return int(g["X"]), int(g["Y"]), int(g["WIDTH"]), int(g["HEIGHT"])
        if IS_WIN:
            import ctypes
            from ctypes import wintypes
            rc = wintypes.RECT()
            ctypes.windll.user32.GetWindowRect(w["id"], ctypes.byref(rc))
            return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        pass
    return None


def nav(key):
    """back / home on the phone: TwinDesk's phone window takes a right click as Back and a middle click as Home."""
    import pyautogui
    box = phone_box()
    if box:
        x, y = box[0] + box[2] // 2, box[1] + box[3] // 2
    else:
        sw, sh = pyautogui.size()
        x, y = sw // 2, sh // 2
    pyautogui.click(x, y, button="right" if key == "back" else "middle")
    time.sleep(1.0)


def status():
    app = find_app()
    on = running()
    api = api_status() if on else None
    w = phone_window() if on else None
    return {"installed": bool(app), "app": app, "running": on, "api": api is not None,
            "connected": bool(api and api.get("connected")), "device": (api or {}).get("device", ""),
            "phone_window": w["title"] if w else "", "download": dict(DOWNLOAD), "system": SYSTEM}


if __name__ == "__main__":
    if "--install" in sys.argv:
        print("downloaded:", install(lambda d, t: print(f"\r{d / 1e6:.0f}/{t / 1e6:.0f} MB", end="", flush=True)))
    print(json.dumps(status(), indent=1))
    if "--focus" in sys.argv:
        print("in front:", focus_phone())
