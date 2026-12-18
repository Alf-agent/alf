"""Always-on wake-word ('alf' / 'alfi') voice & camera service with mic-collision avoidance."""
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import camera, core, media, reasoning, rules, settings
from .agents import ORCH
from .cognition import ui_ack, ui_answer, ui_warn
from .core import CFG, confirm
from .preflight import preflight

COMMANDS = core.__dict__.setdefault("COMMANDS", {})

_SERVICE = {"thread": None, "stop": threading.Event(), "state": "stopped", "cam": False, "last_wake": ""}
_HISTORY = [{"role": "system", "content": ORCH.system}]

_WAKE_SYNONYMS = {
    "alf": ("alf", "alph", "alef", "elf"),
    "alfi": ("alfi", "alfie", "alphy", "alfy"),
}

_CAMERA_INTENT_RE = re.compile(
    r"\b(?:open|start|turn\s+on|enable|use|check|read|show)\s+(?:the\s+|my\s+)?(?:camera|webcam)\b"
    r"|\b(?:look\s+at|see\s+me|what\s+am\s+i\s+holding|in\s+front\s+of\s+(?:the\s+)?camera|take\s+a\s+photo)\b",
    re.I,
)
_BARE_CAMERA_OPEN_RE = re.compile(
    r"^(?:please\s+)?(?:open|start|turn\s+on|enable)\s+(?:the\s+|my\s+)?(?:camera|webcam)(?:\s+(?:please|now))?[.!?]*$",
    re.I,
)


def _wake_variants(wake_words):
    out = []
    for w in wake_words or ("alf", "alfi"):
        low = str(w or "").strip().lower()
        if not low: continue
        out.append(low)
        out.extend(_WAKE_SYNONYMS.get(low, ()))
    return tuple(dict.fromkeys(out))


def extract_wake_command(text, wake_words=None):
    """Return (matched: bool, command_after_wake_word: str).
    Only matches when the user calls Alf by a configured wake word ('alf' / 'alfi').
    """
    raw = str(text or "").strip()
    if not raw:
        return False, ""
    words = _wake_variants(wake_words or rules.load_rules().get("wake_words"))
    if not words:
        return False, ""
    alt = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    lead = rf"^(?:(?:hey|ok|okay|hi|hello|yo|please)\s+)*({alt})(?:\b|[,.:;!?])"
    m = re.match(lead, raw, re.I)
    if m:
        rest = re.sub(r"^[,.:;!?\s-]+", "", raw[m.end():]).strip()
        return True, rest
    # Also allow wake word at the end of a short address, e.g. "check my email, alfi"
    tail = rf"(?:,\s*|\s+)({alt})[.!?]*$"
    m2 = re.search(tail, raw, re.I)
    if m2:
        before = raw[:m2.start()].strip(" ,.;:!?")
        return True, before
    return False, ""


def wants_camera(text):
    return bool(_CAMERA_INTENT_RE.search(str(text or "")))


def is_bare_camera_open(text):
    return bool(_BARE_CAMERA_OPEN_RE.match(str(text or "").strip()))


def _build_service_prompt(prompt, cam_obs="", voice_tone=""):
    parts = []
    if cam_obs:
        parts.append(f"[Live camera observation & user emotion]\n{cam_obs}")
    if voice_tone:
        parts.append(f"[Voice tone & emotion cues]\n{voice_tone}")
    parts.append(
        "[Instruction]\nUnderstand both the user's request and their apparent emotion/tone from the camera and/or voice cues, "
        "and answer directly, empathetically, and concisely."
    )
    parts.append(f"User prompt: {prompt}")
    return "\n\n".join(parts)


def _capture_camera_with_notice(prompt=""):
    print("  📷 Camera active — I can see you.")
    img = settings.global_dir() / "last_camera.jpg"
    camera.capture_frame(img)
    print(f"  📷 captured frame: {str(img).replace(str(Path.home()), '~', 1)}")
    return camera.observe_user_camera(img, prompt)


def _handle_wake_utterance(cmd, tone, use_cam, cfg_svc):
    """Execute one wake-word-triggered command, opening camera or asking follow-up order when needed."""
    followup_secs = int(cfg_svc.get("followup_seconds", 8) or 8)
    speak_replies = bool(cfg_svc.get("speak_replies", True))

    if not cmd:
        print("🔊 Yes, I am listening.")
        media.speak("Yes, I am listening.", wait=True)
        follow = media.listen_with_cues(seconds=0 if sys.stdin.isatty() else followup_secs, auto_stop=True, max_seconds=max(followup_secs, 12))
        cmd = follow.get("text", "")
        tone = follow.get("tone", "") or tone
        if not cmd:
            print("  (no follow-up command heard)")
            return "continue"

    if cmd.strip().lower().rstrip(".!?") in ("stop service", "exit service", "quit service", "stop listening"):
        media.speak("Stopping voice service. Goodbye.", wait=True)
        return "stop"

    cam_needed = use_cam or (bool(cfg_svc.get("open_camera_on_camera_command", True)) and wants_camera(cmd))
    if cam_needed and is_bare_camera_open(cmd):
        print("📷 Opening camera — I can see you. Speak your order now.")
        media.speak("Camera is open and I can see you. Speak your order now.", wait=True)
        follow = media.listen_with_cues(seconds=0, auto_stop=True, max_seconds=max(followup_secs, 15))
        if follow.get("text"):
            cmd = follow["text"]
            tone = follow.get("tone", "") or tone

    print(f"🎙️  [wake] {cmd}")
    if tone:
        print(f"  🎭 voice cues: {tone}")
    print("🔊 Voice received, working on your request.")
    if speak_replies:
        media.speak("Voice received, working on your request.", wait=False)

    obs = ""
    if cam_needed:
        try:
            obs = _capture_camera_with_notice(cmd)
        except Exception as e:
            ui_warn(f"camera skipped: {e}")

    task = _build_service_prompt(cmd, cam_obs=obs, voice_tone=tone)
    ui_ack()
    prev_service_mode = CFG.get("service_mode", False)
    prev_yes = CFG.get("yes", False)
    CFG["service_mode"] = True
    if rules.load_rules().get("constraints", {}).get("never_auto_approve_in_service", True):
        CFG["yes"] = False
    try:
        note = preflight(cmd)
        if note is None:
            reply = "cancelled"
        else:
            _HISTORY[0]["content"] = ORCH.system
            _HISTORY.append({"role": "user", "content": task + note})
            reply = reasoning.think_act_reflect(ORCH, _HISTORY, cmd)
    finally:
        CFG["service_mode"] = prev_service_mode
        CFG["yes"] = prev_yes

    media.wait_speaking()
    ui_answer(reply)
    print("  ✓ Confirmed: your request has been responded to.", flush=True)
    if speak_replies:
        media.speak(reply, wait=True)
        media.speak("Your request has been responded to. I am listening.", wait=True)
    return "continue"


def run_service(stop_event=None, use_cam=False, foreground=True):
    """Run the always-on wake-word ('alf' / 'alfi') voice + camera service."""
    media.ensure_stt_ready()
    stop_ev = stop_event or _SERVICE["stop"]
    stop_ev.clear()
    _SERVICE["cam"] = use_cam
    _SERVICE["state"] = "listening"
    cfg = rules.load_rules()
    svc_cfg = cfg.get("voice_service") or {}
    wake_words = cfg.get("wake_words") or ["alf", "alfi"]
    chunk_secs = max(int(svc_cfg.get("chunk_seconds", 3) or 3), 2)
    avoid_collision = bool(svc_cfg.get("avoid_mic_collision", True))
    require_wake = bool(svc_cfg.get("require_wake_word", True))

    if foreground:
        print(f"🟢 Alf always-on service started (wake words: {', '.join(wake_words)} | camera: {'always' if use_cam else 'on demand'})")
        print("   Avoids microphone collisions with other apps automatically. Press Ctrl+C to stop.", flush=True)
        if svc_cfg.get("speak_replies", True):
            media.speak("Alf service is online. Call me Alf or Alfi whenever you need me.", wait=True)

    yielded_msg = False
    announced_listen = False
    try:
        while not stop_ev.is_set():
            if avoid_collision and media.is_mic_busy_by_other():
                _SERVICE["state"] = "mic_busy"
                announced_listen = False
                if foreground and not yielded_msg:
                    print("  ⏸ microphone is in use by another app — yielding...", flush=True)
                    yielded_msg = True
                stop_ev.wait(1.2)
                continue
            if yielded_msg:
                if foreground: print("  ▶ microphone is free again — resuming wake-word listening", flush=True)
                yielded_msg = False

            _SERVICE["state"] = "listening"
            if foreground and not announced_listen:
                print(f"🎙️  Listening for {' / '.join(wake_words)}...", flush=True)
                announced_listen = True
            try:
                heard_info = media.listen_with_cues(
                    seconds=0,
                    auto_stop=True,
                    silence_sec=1.5,
                    max_seconds=25,
                    start_timeout_sec=max(chunk_secs, 5),
                    quiet=True,
                    stdin_stop=False,
                    stop_event=stop_ev,
                )
            except KeyboardInterrupt:
                break
            except Exception as e:
                _SERVICE["state"] = f"waiting ({type(e).__name__})"
                announced_listen = False
                if foreground: ui_warn(f"service mic pause: {e}")
                stop_ev.wait(2.0)
                continue

            heard = heard_info.get("text", "").strip()
            tone = heard_info.get("tone", "")
            if not heard:
                continue

            if require_wake:
                matched, cmd = extract_wake_command(heard, wake_words)
                if not matched:
                    continue
            else:
                cmd = heard

            _SERVICE["state"] = "processing"
            _SERVICE["last_wake"] = cmd or "(wake word)"
            announced_listen = False
            try:
                status = _handle_wake_utterance(cmd, tone, use_cam, svc_cfg)
                if status == "stop":
                    stop_ev.set()
                    break
            except KeyboardInterrupt:
                break
            except Exception as e:
                ui_warn(f"service task error: {e}")
    finally:
        _SERVICE["state"] = "stopped"
        if foreground:
            print("🔴 Alf service stopped.", flush=True)


def start_background_service(use_cam=False):
    if _SERVICE["thread"] is not None and _SERVICE["thread"].is_alive():
        return "Alf background service is already running."
    media.ensure_stt_ready()
    _SERVICE["stop"].clear()
    t = threading.Thread(target=run_service, kwargs={"stop_event": _SERVICE["stop"], "use_cam": use_cam, "foreground": False}, daemon=True, name="alf-voice-service")
    _SERVICE["thread"] = t
    t.start()
    w = ", ".join(rules.load_rules().get("wake_words") or ["alf", "alfi"])
    return f"🟢 Alf background voice service started (wake words: {w}; yields automatically when mic is busy)."


def stop_background_service():
    _SERVICE["stop"].set()
    t = _SERVICE.get("thread")
    if t is not None and t.is_alive():
        t.join(timeout=5)
    _SERVICE["state"] = "stopped"
    return "🔴 Alf background voice service stopped."


def launchd_plist_path():
    return Path.home() / "Library" / "LaunchAgents" / "com.alf.voice.plist"


def install_launchd_service(use_cam=False):
    if sys.platform != "darwin":
        return "LaunchAgent installation is macOS-only; on Linux run: alf --service"
    plist = launchd_plist_path()
    if not confirm(f"Install macOS LaunchAgent at {plist} so Alf runs at login?"):
        return "denied by user"
    args = [sys.executable, "-m", "alf", "--service", "-w", str(core.ROOT)]
    if use_cam: args.append("--camera")
    log_out = settings.global_dir() / "service.log"
    log_err = settings.global_dir() / "service.err.log"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        '  <key>Label</key><string>com.alf.voice</string>\n'
        '  <key>ProgramArguments</key><array>\n'
        + "".join(f"    <string>{a}</string>\n" for a in args)
        + '  </array>\n'
        '  <key>RunAtLoad</key><true/>\n'
        '  <key>KeepAlive</key><true/>\n'
        f'  <key>StandardOutPath</key><string>{log_out}</string>\n'
        f'  <key>StandardErrorPath</key><string>{log_err}</string>\n'
        '</dict></plist>\n'
    )
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_text(xml, encoding="utf-8")
    subprocess.run(["launchctl", "unload", str(plist)], capture_output=True, check=False)
    r = subprocess.run(["launchctl", "load", str(plist)], capture_output=True, text=True, check=False)
    return f"installed and loaded {plist}" if r.returncode == 0 else f"wrote {plist} (launchctl note: {r.stderr.strip() or 'run launchctl load'})"


def uninstall_launchd_service():
    plist = launchd_plist_path()
    if not plist.is_file():
        return f"no LaunchAgent found at {plist}"
    if not confirm(f"Remove macOS LaunchAgent {plist}?"):
        return "denied by user"
    subprocess.run(["launchctl", "unload", str(plist)], capture_output=True, check=False)
    plist.unlink(missing_ok=True)
    return f"uninstalled {plist}"


def _service_cmd(arg):
    parts = arg.split()
    sub = parts[0].lower() if parts else "status"
    use_cam = "--cam" in parts or "--camera" in parts
    if sub == "start":
        try: print(start_background_service(use_cam=use_cam))
        except Exception as e: print(f"❌ {e}")
    elif sub == "stop":
        print(stop_background_service())
    elif sub == "install":
        print(install_launchd_service(use_cam=use_cam))
    elif sub == "uninstall":
        print(uninstall_launchd_service())
    elif sub == "status":
        running = _SERVICE["thread"] is not None and _SERVICE["thread"].is_alive()
        w = ", ".join(rules.load_rules().get("wake_words") or ["alf", "alfi"])
        print(f"service: {'running' if running else 'stopped'} ({_SERVICE['state']}) | wake words: {w} | cam: {_SERVICE['cam']} | mic busy: {media.is_mic_busy_by_other()}")
        if launchd_plist_path().is_file():
            print(f"launchd: installed ({launchd_plist_path()})")
    else:
        print("usage: /service [status] | /service start [--cam] | /service stop | /service install [--cam] | /service uninstall")


COMMANDS["/service"] = _service_cmd
