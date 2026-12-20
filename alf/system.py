"""Control the computer on request: apps, volume, media, screen, appearance, Wi-Fi, screenshots, System Settings.

Every action asks first, unless it is harmless AND the user asked for exactly that (e.g. "open Spotify", "volume up" said
directly). In the voice service the question is asked out loud (yes / no). If macOS blocks an action (Automation or
Accessibility privacy), the reply says where to allow it. Read-only checks (battery, volume level) never ask.
"""
import datetime
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import core, settings
from .agents import ORCH
from .core import CFG, tool

CFG.setdefault("system_confirm", "smart")   # smart: ask before every action except harmless ones the user asked for directly | always
settings.SCALARS.update({"system_confirm": "str"})

_EXPLICIT = {"on": False}                    # set while the instant path runs an action the user just asked for in so many words
_HARMLESS = {"open_app", "volume", "media", "screenshot", "settings"}


def _mac(): return sys.platform == "darwin"


def _allow(kind, question):
    """Ask before acting (voice in the service, terminal otherwise). Harmless + explicitly asked = no question."""
    if CFG.get("system_confirm", "smart") != "always" and _EXPLICIT["on"] and kind in _HARMLESS: return True
    return core.confirm(question)


def _osa(script, timeout=15):
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return False, ("macOS is waiting for your permission — look for a dialog asking to let the app that runs Alf control another app, "
                       "click OK, then ask again (or allow it in System Settings → Privacy & Security → Automation).")
    if r.returncode == 0: return True, r.stdout.strip()
    err = (r.stderr or r.stdout).strip()
    if "-1743" in err or "not allowed to send" in err.lower() or "not authorized" in err.lower():
        return False, ("macOS blocked this. Allow it in System Settings → Privacy & Security → Automation: turn on the app that runs Alf "
                       "(Terminal / iTerm / VS Code) for the app being controlled, then try again.")
    if "-25211" in err or "assistive" in err.lower() or "accessibility" in err.lower():
        return False, ("macOS blocked this. Allow it in System Settings → Privacy & Security → Accessibility: add the app that runs Alf "
                       "(Terminal / iTerm / VS Code), then try again.")
    return False, err[:300] or f"osascript failed ({r.returncode})"


def _q(name): return str(name).replace("\\", "").replace('"', "")


def app_installed(name):
    name = str(name or "").strip()
    if not name or len(name) > 60: return False
    if _mac(): return subprocess.run(["open", "-Ra", name], capture_output=True, check=False).returncode == 0
    return bool(shutil.which(name.lower().replace(" ", "-")) or shutil.which(name.lower()))


# ---------------------------------------------------------------- tools
@tool("Open (launch) an application on this computer by name, e.g. Spotify, Music, Calendar, Notes, Visual Studio Code, Finder. "
      "Asks the user first unless they asked for exactly this.", name=("string", "Application name"))
def open_app(name):
    if not app_installed(name): return f"ERROR: no application named '{name}' is installed"
    if not _allow("open_app", f"Open the app {name}?"): return "denied by user"
    if _mac(): r = subprocess.run(["open", "-a", name], capture_output=True, text=True, check=False)
    elif sys.platform.startswith("win"): r = subprocess.run(["cmd", "/c", "start", "", name], capture_output=True, text=True, check=False)
    else: r = subprocess.run([shutil.which(name.lower()) or name], capture_output=True, text=True, check=False)
    return f"opened {name}" if r.returncode == 0 else f"ERROR: could not open {name}: {(r.stderr or '').strip()[:200]}"


@tool("Quit an application by name. Always asks the user first (unsaved work may be lost).", name=("string", "Application name"))
def quit_app(name):
    if not _mac(): return "ERROR: quitting apps is only supported on macOS"
    if not _allow("quit_app", f"Quit {name}? Unsaved work in it may be lost."): return "denied by user"
    ok, out = _osa(f'tell application "{_q(name)}" to quit')
    return f"quit {name}" if ok else f"ERROR: {out}"


@tool("Change the sound volume: a level 0-100, or up / down / mute / unmute.", level=("string", "0-100, up, down, mute or unmute"))
def set_volume(level):
    if not _mac(): return "ERROR: volume control is only supported on macOS"
    lv = str(level).strip().lower().rstrip("%")
    _, cur = _osa("output volume of (get volume settings)")
    cur_n = int(cur) if str(cur).isdigit() else 50
    if lv in ("mute", "unmute"):
        if not _allow("volume", f"{lv.capitalize()} the sound?"): return "denied by user"
        ok, out = _osa(f"set volume output muted {'true' if lv == 'mute' else 'false'}")
        return (("muted" if lv == "mute" else "unmuted") + " the sound") if ok else f"ERROR: {out}"
    target = min(100, cur_n + 15) if lv == "up" else max(0, cur_n - 15) if lv == "down" else int(lv) if lv.isdigit() else None
    if target is None: return "ERROR: level must be 0-100, up, down, mute or unmute"
    target = max(0, min(100, target))
    if not _allow("volume", f"Set the volume to {target}%?"): return "denied by user"
    ok, out = _osa(f"set volume output volume {target} without output muted")
    return f"volume set to {target}%" if ok else f"ERROR: {out}"


@tool("Control music playback in Music or Spotify: play, pause, next, previous.",
      action=("string", "play | pause | next | previous"), app=("string", "Music or Spotify (default: whichever is running)", False))
def media_control(action, app=""):
    if not _mac(): return "ERROR: media control is only supported on macOS"
    act = {"play": "play", "pause": "pause", "stop": "pause", "next": "next track", "skip": "next track",
           "previous": "previous track", "back": "previous track", "resume": "play"}.get(str(action).lower().strip())
    if not act: return "ERROR: action must be play, pause, next or previous"
    if not app:
        _, running = _osa('tell application "System Events" to get name of every process whose background only is false')
        app = "Spotify" if "Spotify" in (running or "") else "Music"
    if not _allow("media", f"{act.capitalize()} in {app}?"): return "denied by user"
    ok, out = _osa(f'tell application "{_q(app)}" to {act}')
    return f"{act} in {app}" if ok else f"ERROR: {out}"


_ACTIONS = {
    "lock_screen": ("Lock the screen now?", "lock"),
    "sleep_display": ("Turn the display off (sleep) now?", "sleep"),
    "dark_mode_on": ("Turn dark mode on?", "appearance"),
    "dark_mode_off": ("Turn dark mode off (light mode)?", "appearance"),
    "dark_mode_toggle": ("Switch between dark and light mode?", "appearance"),
    "wifi_on": ("Turn Wi-Fi on?", "network"),
    "wifi_off": ("Turn Wi-Fi off? You will lose internet access, and I need it to answer.", "network"),
    "screenshot": ("Take a screenshot and save it to your Desktop?", "screenshot"),
    "empty_trash": ("Empty the Trash? Files in it are deleted for good.", "trash"),
}


@tool("Do a system action: " + ", ".join(_ACTIONS) + ". Always asks the user first, except a screenshot they asked for directly.",
      action=("string", "One of: " + ", ".join(_ACTIONS)))
def system_action(action):
    act = str(action).strip().lower().replace(" ", "_").replace("-", "_")
    if act not in _ACTIONS: return "ERROR: unknown action. Use one of: " + ", ".join(_ACTIONS)
    if not _mac(): return "ERROR: system actions are only supported on macOS"
    question, kind = _ACTIONS[act]
    if not _allow(kind, question): return "denied by user"
    if act == "lock_screen":
        ok, out = _osa('tell application "System Events" to keystroke "q" using {control down, command down}')
        return "locked the screen" if ok else f"ERROR: {out}"
    if act == "sleep_display":
        r = subprocess.run(["pmset", "displaysleepnow"], capture_output=True, text=True, check=False)
        return "display is sleeping" if r.returncode == 0 else f"ERROR: {r.stderr.strip()[:200]}"
    if act.startswith("dark_mode"):
        val = {"dark_mode_on": "true", "dark_mode_off": "false", "dark_mode_toggle": "not dark mode"}[act]
        ok, out = _osa(f"tell application \"System Events\" to tell appearance preferences to set dark mode to {val}")
        return ("dark mode " + ("on" if act == "dark_mode_on" else "off" if act == "dark_mode_off" else "switched")) if ok else f"ERROR: {out}"
    if act.startswith("wifi"):
        dev = "en0"
        try:
            hw = subprocess.run(["networksetup", "-listallhardwareports"], capture_output=True, text=True, check=False).stdout
            m = re.search(r"Hardware Port: Wi-Fi\nDevice: (\S+)", hw)
            dev = m.group(1) if m else dev
        except Exception: pass
        r = subprocess.run(["networksetup", "-setairportpower", dev, "on" if act == "wifi_on" else "off"], capture_output=True, text=True, check=False)
        return f"Wi-Fi turned {'on' if act == 'wifi_on' else 'off'}" if r.returncode == 0 else f"ERROR: {r.stderr.strip()[:200]}"
    if act == "screenshot":
        path = Path.home() / "Desktop" / f"Screenshot {datetime.datetime.now():%Y-%m-%d at %H.%M.%S}.png"
        r = subprocess.run(["screencapture", "-x", str(path)], capture_output=True, text=True, check=False)
        if r.returncode != 0 or not path.exists():
            return "ERROR: screenshot failed — allow Screen Recording for the app that runs Alf in System Settings → Privacy & Security"
        return f"saved a screenshot to {path}"
    if act == "empty_trash":
        ok, out = _osa('tell application "Finder" to empty trash', timeout=120)
        return "emptied the Trash" if ok else f"ERROR: {out}"
    return "ERROR: not implemented"


_PANES = {"wifi": "com.apple.wifi-settings-extension", "bluetooth": "com.apple.BluetoothSettings", "sound": "com.apple.Sound-Settings.extension",
          "display": "com.apple.Displays-Settings.extension", "privacy": "com.apple.settings.PrivacySecurity.extension",
          "battery": "com.apple.Battery-Settings.extension", "network": "com.apple.Network-Settings.extension",
          "notifications": "com.apple.Notifications-Settings.extension", "keyboard": "com.apple.Keyboard-Settings.extension"}


@tool("Open System Settings, optionally at a section: " + ", ".join(_PANES) + ".", section=("string", "Section name (optional)", False))
def open_system_settings(section=""):
    if not _mac(): return "ERROR: only supported on macOS"
    sec = str(section or "").lower().strip()
    if not _allow("settings", f"Open System Settings{' → ' + sec if sec else ''}?"): return "denied by user"
    url = f"x-apple.systempreferences:{_PANES[sec]}" if sec in _PANES else ""
    r = subprocess.run(["open", url] if url else ["open", "-a", "System Settings"], capture_output=True, text=True, check=False)
    return f"opened System Settings{' at ' + sec if url else ''}" if r.returncode == 0 else f"ERROR: {r.stderr.strip()[:200]}"


@tool("Read the computer's status without changing anything: battery, volume level, Wi-Fi network, running apps.")
def system_status():
    if not _mac(): return "ERROR: only supported on macOS"
    out = []
    b = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, check=False).stdout
    m = re.search(r"(\d+)%;\s*([^;]+)", b)
    if m: out.append(f"battery {m.group(1)}% ({m.group(2).strip()})")
    ok, v = _osa("output volume of (get volume settings)")
    if ok: out.append(f"volume {v}%")
    ok, apps = _osa('tell application "System Events" to get name of every process whose background only is false')
    if ok: out.append("running apps: " + apps)
    return "; ".join(out) or "no status available"


# ---------------------------------------------------------------- instant path for plain commands (no model call)
_VOL = re.compile(r"^(?:please\s+)?(?:turn\s+(?:the\s+)?(?:volume|sound)\s+(?P<ud>up|down)|(?:volume|sound)\s+(?P<ud2>up|down)|"
                  r"(?:set\s+(?:the\s+)?)?(?:volume|sound)\s+(?:to\s+)?(?P<n>\d{1,3})\s*%?|(?P<m>mute|unmute)(?:\s+(?:the\s+)?(?:sound|volume))?)"
                  r"(?:\s+please)?$", re.I)
_VOL_FA = re.compile(r"^صدا(?:\s*(?:رو|را))?\s*(?P<ud>کم|زیاد|قطع|وصل)\s*کن$")
_MEDIA = re.compile(r"^(?:please\s+)?(?P<a>play|pause|resume|stop|next|skip|previous)(?:\s+(?:the\s+)?(?:music|song|track|it))?(?:\s+(?:on|in)\s+(?P<app>spotify|music))?$", re.I)
_SYS = [
    (re.compile(r"^(?:please\s+)?lock\s+(?:the\s+|my\s+)?(?:screen|computer|mac)$|^صفحه(?:\s*(?:رو|را))?\s*قفل\s*کن$", re.I), "lock_screen"),
    (re.compile(r"^(?:turn\s+on\s+dark\s+mode|dark\s+mode\s+on|enable\s+dark\s+mode|switch\s+to\s+dark\s+mode)$|^حالت تاریک(?:\s*(?:رو|را))?\s*روشن\s*کن$", re.I), "dark_mode_on"),
    (re.compile(r"^(?:turn\s+off\s+dark\s+mode|dark\s+mode\s+off|disable\s+dark\s+mode|switch\s+to\s+light\s+mode|light\s+mode)$", re.I), "dark_mode_off"),
    (re.compile(r"^(?:take\s+a\s+)?screenshot$|^(?:take|grab)\s+a\s+screen\s*shot$|^اسکرین\s*شات\s*بگیر$", re.I), "screenshot"),
    (re.compile(r"^turn\s+(?P<x>on|off)\s+(?:the\s+)?wi-?fi$|^wi-?fi\s+(?P<y>on|off)$", re.I), "wifi"),
]
_OPEN = re.compile(r"^(?:please\s+)?(?:open|launch|start|run)\s+(?:the\s+|my\s+)?(?P<n>[\w .&+-]{2,40}?)(?:\s+app)?(?:\s+please)?$|^(?P<f>[\w .&+-]{2,40}?)\s+(?:رو|را)\s*باز\s*کن$", re.I)
_QUIT = re.compile(r"^(?:please\s+)?(?:quit|close)\s+(?:the\s+|my\s+)?(?P<n>[\w .&+-]{2,40}?)(?:\s+app)?(?:\s+please)?$", re.I)


def parse_command(text):
    t = " ".join(str(text or "").split()).strip().rstrip(".!?؟").strip()
    if not t or len(t) > 80: return None
    m = _VOL.match(t)
    if m: return "set_volume", {"level": (m.group("ud") or m.group("ud2") or m.group("n") or m.group("m")).lower()}
    m = _VOL_FA.match(t)
    if m: return "set_volume", {"level": {"کم": "down", "زیاد": "up", "قطع": "mute", "وصل": "unmute"}[m.group("ud")]}
    m = _MEDIA.match(t)
    if m: return "media_control", {"action": m.group("a").lower(), "app": (m.group("app") or "").capitalize()}
    for rx, act in _SYS:
        m = rx.match(t)
        if m:
            if act == "wifi": act = "wifi_" + (m.group("x") or m.group("y")).lower()
            return "system_action", {"action": act}
    m = _QUIT.match(t)
    if m and app_installed(m.group("n")): return "quit_app", {"name": m.group("n")}
    m = _OPEN.match(t)
    name = m and (m.group("n") or m.group("f"))
    if name and app_installed(name): return "open_app", {"name": name}
    return None


def try_quick(text):
    """Run a plain system command at once (e.g. 'open Spotify', 'volume up', 'lock the screen'). None = needs the model."""
    cmd = parse_command(text)
    if not cmd: return None
    fn = {"set_volume": set_volume, "media_control": media_control, "system_action": system_action,
          "open_app": open_app, "quit_app": quit_app}[cmd[0]]
    _EXPLICIT["on"] = True
    try: res = fn(**cmd[1])
    finally: _EXPLICIT["on"] = False
    if res.startswith("ERROR"): return "⛔ " + res[len("ERROR: "):]
    if res == "denied by user": return "cancelled"
    return "✅ " + res[0].upper() + res[1:]


_TOOLS = ("open_app", "quit_app", "set_volume", "media_control", "system_action", "open_system_settings", "system_status")
ORCH.tools = list(ORCH.tools) + [t for t in _TOOLS if t not in ORCH.tools]
ORCH.system += (" Computer control: you can open or quit apps (open_app, quit_app), change the volume (set_volume), control music "
                "(media_control), lock the screen, sleep the display, switch dark mode, turn Wi-Fi on/off, take a screenshot or empty the "
                "Trash (system_action), open System Settings (open_system_settings) and read status (system_status). These tools ask the "
                "user for permission themselves — just call them when the user asks; never do such actions unasked.")
