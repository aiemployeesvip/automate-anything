"""desktop.py - the few things that differ between Windows, macOS and Linux, in one place.

  window_title()      title of the window in front
  minimize_active()   minimize the window in front (used by --hide)
  type_text(text)     type any text, accents and emoji included
  launch(name)        start an app by its everyday name ("firefox", "terminal", "files", ...); True if started
  MOD                 the shortcut key: "command" on macOS, "ctrl" elsewhere (ctrl+l / cmd+l, ...)
"""
import platform
import shutil
import subprocess
import sys
import time

import pyautogui

SYSTEM = platform.system()          # "Windows", "Darwin" (macOS) or "Linux"
IS_WIN, IS_MAC, IS_LINUX = SYSTEM == "Windows", SYSTEM == "Darwin", SYSTEM == "Linux"
MOD = "command" if IS_MAC else "ctrl"

# Everyday app names -> how to start them on each system (tried in order).
APPS = {
    "firefox": {"Linux": ["firefox"], "Windows": ["firefox"], "Darwin": ["Firefox"]},
    "google chrome": {"Linux": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
                      "Windows": ["chrome"], "Darwin": ["Google Chrome"]},
    "chromium": {"Linux": ["chromium", "chromium-browser"], "Windows": ["chromium"], "Darwin": ["Chromium"]},
    "edge": {"Linux": ["microsoft-edge"], "Windows": ["msedge"], "Darwin": ["Microsoft Edge"]},
    "terminal": {"Linux": ["gnome-terminal", "x-terminal-emulator", "konsole", "xfce4-terminal", "xterm"],
                 "Windows": ["wt", "cmd"], "Darwin": ["Terminal"]},
    "files": {"Linux": ["nautilus", "thunar", "dolphin", "nemo"], "Windows": ["explorer"], "Darwin": ["Finder"]},
    "text editor": {"Linux": ["gnome-text-editor", "gedit", "kate", "mousepad"], "Windows": ["notepad"], "Darwin": ["TextEdit"]},
    "calculator": {"Linux": ["gnome-calculator", "kcalc"], "Windows": ["calc"], "Darwin": ["Calculator"]},
    "settings": {"Linux": ["gnome-control-center"], "Windows": ["ms-settings:"], "Darwin": ["System Settings"]},
}
ALIASES = {"chrome": "google chrome", "notepad": "text editor", "textedit": "text editor", "explorer": "files",
           "finder": "files", "file manager": "files", "fire fox": "firefox", "microsoft edge": "edge"}


def window_title():
    try:
        if IS_WIN:
            import ctypes
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            n = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            ctypes.windll.user32.GetWindowTextW(hwnd, buf, n + 1)
            return buf.value
        if IS_MAC:
            script = ('tell application "System Events" to set p to first application process whose frontmost is true\n'
                      'set n to name of p\ntry\nset w to name of front window of p\non error\nset w to ""\nend try\n'
                      'if w is "" then return n\nreturn w & " - " & n')
            return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3).stdout.strip()
        return subprocess.run(["xdotool", "getactivewindow", "getwindowname"], capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        return ""


def minimize_active():
    try:
        if IS_WIN:
            import ctypes
            ctypes.windll.user32.ShowWindow(ctypes.windll.user32.GetForegroundWindow(), 6)   # SW_MINIMIZE
        elif IS_MAC:
            pyautogui.hotkey("command", "m")
        else:
            subprocess.run(["xdotool", "getactivewindow", "windowminimize"], timeout=3)
    except Exception:
        pass


def type_text(text, interval=0.05):
    """pyautogui only types plain ASCII reliably; anything else goes through the system's own typing or the clipboard."""
    if text.isascii():
        pyautogui.write(text, interval=interval)
        return
    if IS_LINUX and shutil.which("xdotool"):
        subprocess.run(["xdotool", "type", "--delay", str(int(interval * 1000)), "--", text], timeout=60)
        return
    try:
        import pyperclip
        old = pyperclip.paste()
        pyperclip.copy(text)
        pyautogui.hotkey(MOD, "v")
        time.sleep(0.3)
        pyperclip.copy(old)
    except Exception:   # no clipboard helper: type what we can
        pyautogui.write(text, interval=interval)


def app_commands(name):
    key = ALIASES.get(name.lower(), name.lower())
    return APPS.get(key, {}).get(SYSTEM, [name if IS_MAC else name.lower().replace(" ", "-")])


def launch(name):
    """Start an app by name. Returns the command used, or None if this system doesn't have it."""
    for cmd in app_commands(name):
        try:
            if IS_MAC:
                if subprocess.run(["open", "-a", cmd], capture_output=True, timeout=10).returncode == 0:
                    return cmd
            elif IS_WIN:
                if cmd.endswith(":") or shutil.which(cmd):
                    subprocess.Popen(["cmd", "/c", "start", "", cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    return cmd
            elif shutil.which(cmd):
                subprocess.Popen([cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return cmd
        except (OSError, subprocess.SubprocessError):
            continue
    return None


if __name__ == "__main__":   # quick self-check
    print(f"system: {SYSTEM}  shortcut key: {MOD}")
    print(f"window in front: {window_title()!r}")
    print("apps:", {n: app_commands(n) for n in APPS})
    sys.exit(0)
