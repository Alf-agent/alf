"""Command line, REPL, doctor and entry point."""
import argparse
import importlib
import readline
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from .agents import AGENTS, ORCH
from .camera import capture_frame, list_cameras, observe_user_camera
from .cognition import _cog_command, ui_ack, ui_answer, ui_banner, ui_error, ui_prompt, ui_warn
from .core import set_root, CFG, ROOT, client
from .deps import DEPS, PENDING, have, install_hint, install_package, stt_key
from .fs import _ui_command
from . import lang, tts
from .media import default_mic, ensure_stt_ready, has_stt, list_mics, listen_with_cues, speak, stop_speaking, wait_speaking
from .preflight import preflight
from . import reasoning, service, settings, tasks
from .runner import delegate
from .ui import splash
from .settings import handle_command as _settings_command, use_model_cli as _settings_use

def think_act_reflect(_agent, msgs, line):
    """Run a typed request in its own new task session (alf.session replaces this with its task queue)."""
    content = msgs.pop()["content"] if msgs and msgs[-1].get("role") == "user" else line
    return tasks.run(content, line)

for _m in ['deps', 'fs', 'web', 'docs', 'tts', 'media', 'lang', 'camera', 'scene', 'music', 'agents', 'memory', 'reasoning', 'cognition', 'runner', 'preflight', 'ui', 'workdir', 'models', 'vault', 'plugins', 'connectors', 'rules', 'browser', 'system', 'codebase', 'social', 'service', 'session']: importlib.import_module(__package__ + "." + _m)   # registers the tools without binding module names

def doctor():
    r = subprocess.run("ollama --version", shell=True, capture_output=True, text=True, check=False)
    print("ollama:", (r.stdout + r.stderr).strip() or "not found")
    missing = []
    for key, (_, pkg) in DEPS.items():
        ok = have(key); print(f"{pkg:18} {'ok' if ok else 'MISSING -> ' + install_hint(key)}")
        if not ok: missing.append(key)
    for b in ("say", "piper"): print(f"{b:18}", shutil.which(b) or "not found (TTS needs macOS say or piper)")
    cams = list_cameras()
    print("cameras:          ", ", ".join(f"[{d}] {lbl}" for d, lbl in cams) if cams else "none detected (or ffmpeg missing)")
    mics = list_mics()
    print("microphones:      ", (", ".join(f"[{d}] {lbl}" for d, lbl in mics) + f" (active: {default_mic()})") if mics else f"default ({default_mic()})")
    print("vision model:     ", CFG.get("vision_model") or "auto (uses active or detected vision model)")
    pips = [DEPS[k][1] for k in missing if DEPS[k][0] == "pip" and k not in ("mlx_whisper", "faster_whisper")]
    if pips: print("\ninstall all missing Python packages at once:\n  " + " ".join([sys.executable, "-m", "pip", "install", *pips]) + "\n  or inside the agent: /install")
    print("note: STT needs only ONE of mlx-whisper (Apple Silicon) / faster-whisper")
    try:
        if not str(CFG["image_url"]).startswith(("http://", "https://")): raise ValueError("image_url must be an http(s) URL")
        with urllib.request.urlopen(CFG["image_url"], timeout=3):
            print("image backend: reachable", CFG["image_url"])
    except Exception as e:
        print("image backend: NOT reachable", CFG["image_url"], f"({type(e).__name__})")
    try:
        print("llm endpoint OK:", ", ".join(m.id for m in client.models.list().data)[:200])
        probe = {"type": "function", "function": {"name": "ping", "description": "Call with value ok.",
                 "parameters": {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}}}
        m = client.chat.completions.create(model=CFG["model"], tools=[probe], temperature=0,
            messages=[{"role": "user", "content": "Call the ping tool with value ok."}]).choices[0].message
        print("tool calling:", "OK" if m.tool_calls else "NOT WORKING (update Ollama / llama-server --jinja)")
    except Exception as e:
        print("llm endpoint ERROR:", e)


HELP = """talking to Alf:
  just type (or say) what you want, in English or Persian - e.g. 'open chrome', 'what does service.py do?', 'ساعت چنده؟'
  Alf answers in the language you used; 'speak Persian' / 'فارسی صحبت کن' / 'answer in English' switches for later replies too
  voice service (alf --service): silent until called - say 'Alf, <request>' / 'Alfi, <request>' (or 'الف، ...' / 'آلفی، ...');
  just the name -> it says 'Yes?' and waits; 'Alf, stop service' stops it. /voice = a conversation without the wake word

commands:
  <text>            task for the orchestrator (it picks the right sub-agents)
  @name <text>      talk to one sub-agent: @coder @tester @reviewer @researcher @writer @designer @downloader @architect
  open chrome       open a browser by name (chrome, firefox, safari, edge, brave...); also 'open firefox and go to github.com',
                    'open chrome and start sending mail [to a@b.com] [about ...]' - in the CLI and with the voice service
  /browser [name] [url]  list installed browsers / open one       /code [--deep] [question]  project map / explain the code with the current model
  /tools            show which tools each agent has
  /install [name]   install missing dependencies (asks approval for each); no name = everything that was reported missing
  /speak            toggle reading replies aloud
  /tts [install [en|fa]|voices|voice <name>|test]  voices: /tts install adds natural local English (Kokoro) and Persian (Piper) voices
  /voice [--cam] [--once] [--manual] [sec]  voice conversation: it stops listening when you pause (Enter also stops; --manual = only Enter); Ctrl+C or say 'stop' to exit
  /service [status|start|stop|install|uninstall]  always-on wake-word ('alf'/'alfi') voice & camera service
  /camera [prompt]  capture a camera frame and describe or act on it (alias: /see)
  /rules [show|init|sample|sync]  constraints, rules, and daily platforms/emails config
  /ws <path>        change workspace
  /model            list models; /model <name> switches (a new model asks for URL and token);  /model add|token|default|remove
  /settings         show settings; /settings set <key> <value> [--workspace]   (files: ~/.alf/settings.json, <workspace>/.alf/settings.json)
  /yes              toggle auto-approve (shell commands, deletes)
  /tasks [id]       every request runs in its own task session; list them or show one
  /reset            drop all task sessions         /doctor   check dependencies
  /rtl auto|native|shape|off   Persian/Arabic display mode      /clear   clear screen
  /memory           show memory (working, episodic, semantic, skills); /memory add <fact> | forget <id> | clear <kind>
  /skills           list skills;  /skill new|add|show|delete|on|off <name>   (agent-made skills need your approval)
  /cog on|off       toggle think/act/reflect + memory
  /connect          connect external tools (email servers, Figma, Gmail, Drive, GitHub, Slack, Notion, ...)
  /vault            manage stored secrets safely (values never shown to models)
  /plugins  /mcp    plugins and MCP tool servers
  /help   /exit"""


def _handle_primary_command(line, msgs):
    if _cog_command(line) or _ui_command(line) or _settings_command(line): return msgs, True
    if line == "/help": print(HELP); return msgs, True
    if line == "/splash": splash(); return msgs, True
    if line == "/doctor": doctor(); return msgs, True
    if line == "/reset": tasks.clear(); print("task sessions cleared"); return msgs[:1], True
    return msgs, False


def _handle_runtime_command(line, msgs):
    if line == "/yes":
        CFG["yes"] = not CFG["yes"]; print("auto-approve:", CFG["yes"]); return msgs, True
    if line.startswith("/install"):
        names = line.split()[1:] or sorted(PENDING)
        if not names: print("nothing pending. run /doctor to see what is missing")
        for name in names: print(install_package(name))
        return msgs, True
    if line == "/speak":
        CFG["speak"] = not CFG["speak"]
        if not CFG["speak"]: stop_speaking()
        print("speak replies:", CFG["speak"])
        return msgs, True
    cmd = line.partition(" ")[0]
    if cmd in ("/camera", "/see"):
        return _camera_command(line, msgs), True
    if cmd == "/voice":
        _voice_command(line, msgs)
        return msgs, True
    if line == "/tools":
        for agent in [ORCH, *AGENTS.values()]: print(f"{agent.name:12} {', '.join(agent.tools)}")
        return msgs, True
    return _handle_workspace_command(line, msgs)


def _handle_workspace_command(line, msgs):
    if line.startswith("/model "):
        CFG["model"] = line.split(None, 1)[1]; print("model:", CFG["model"]); return msgs, True
    if line.startswith("/ws "):
        set_root(Path(line.split(None, 1)[1]).expanduser().resolve())
        ROOT.mkdir(parents=True, exist_ok=True); print("workspace:", ROOT); return msgs, True
    return msgs, False


def _handle_command(line, msgs):
    for handler in (_handle_primary_command, _handle_runtime_command):
        msgs, handled = handler(line, msgs)
        if handled: return msgs, True
    return msgs, False


def _run_task(line, msgs):
    if line.startswith("@"):
        ui_ack(); name, _, task = line[1:].partition(" "); ui_answer(delegate(name, task))
        return msgs
    ui_ack(); note = preflight(line)
    if note is None: print("cancelled\n"); return msgs
    msgs.append({"role": "user", "content": line + note})
    reply = think_act_reflect(ORCH, msgs, line); ui_answer(reply)
    if CFG["speak"]: speak(reply)
    return msgs


def _build_multimodal_prompt(prompt, cam_obs="", voice_tone=""):
    """Combine user prompt with camera visual/emotion observation and voice tone cues for the model."""
    parts = []
    if cam_obs:
        parts.append(f"[Live camera observation & user emotion]\n{cam_obs}")
    if voice_tone:
        parts.append(f"[Voice tone & emotion cues]\n{voice_tone}")
    if not parts:
        return prompt
    parts.append(
        "[Instruction]\nUnderstand both the user's request and their apparent emotion/tone from the camera and/or voice cues, "
        "and answer directly, empathetically, and concisely."
    )
    parts.append(f"User prompt: {prompt}")
    return "\n\n".join(parts)


def _capture_camera_note(question=""):
    print("  📷 Camera active — I can see you.")
    if CFG["speak"]:
        speak("I can see you through the camera.", wait=False)
    img = settings.global_dir() / "last_camera.jpg"
    capture_frame(img)
    print(f"  📷 captured frame: {str(img).replace(str(Path.home()), '~', 1)}")
    return observe_user_camera(img, question)


def _confirm_responded(speak_reply=False, reply="", force_speak=False):
    print("  ✓ Confirmed: your request has been responded to.")
    if speak_reply and (force_speak or CFG["speak"]):
        if reply:
            speak(reply, wait=True)
        speak("Your request has been responded to.", wait=True)


def _camera_command(line, msgs):
    _, _, prompt = line.partition(" ")
    prompt = prompt.strip()
    sess = sys.modules.get(__package__ + ".session")
    ui_ack()
    obs = _capture_camera_note(prompt)
    print("  ✓ Camera received — processing your request and visual emotion...")
    user_req = prompt or "Describe what you see on camera, note my apparent expression or emotion, and greet or help me appropriately."
    task = _build_multimodal_prompt(user_req, cam_obs=obs)
    if sess and (sess.STATE.get("job") is not None or not sess._Q.empty()):  # pylint: disable=protected-access
        return _run_task(task, msgs)
    reply = _run_sync_task(task, msgs, raw_prompt=user_req)
    wait_speaking()
    ui_answer(reply)
    _confirm_responded(speak_reply=True, reply=reply)
    return msgs


def _run_sync_task(task, _msgs=None, raw_prompt=None):
    """Run one request now, in its own new task session (voice, camera): it never sees or continues an earlier task."""
    note = preflight(raw_prompt if raw_prompt is not None else task)
    if note is None: return "cancelled"
    return tasks.run(task + note, raw_prompt or task)


def _voice_loop(msgs, use_cam=False, seconds=0, auto_stop=True, once=False):
    sess = sys.modules.get(__package__ + ".session")
    if sess and (sess.STATE.get("job") is not None or not sess._Q.empty()):  # pylint: disable=protected-access
        ui_warn("wait for running/queued tasks to finish before starting /voice")
        return
    if not has_stt():
        key = stt_key()
        ui_warn(f"speech-to-text ({key}) is not installed yet")
        if sys.stdin.isatty():
            res = install_package(key)
            print("  " + res)
        if not has_stt():
            ui_warn(f"install STT first ({install_hint(key)}) or configure STT_URL")
            return
    try:
        ensure_stt_ready()
        tts.preload()
    except Exception as e:
        ui_warn(str(e))
        return
    prev_speak = CFG["speak"]
    CFG["speak"] = True
    print(f"🎙️  voice mode ON{' (+camera)' if use_cam else ''} — " + ("I stop listening when you pause" if auto_stop else "press Enter when you finish speaking")
          + "; say 'stop' or press Ctrl+C to exit")
    prompt_cue = "Hi, I am watching the camera and started listening." if use_cam else "Hi, I started listening."

    def _on_recorded():
        print("✓ Finished listening.")
        speak("Finished listening.", wait=True)

    try:
        while True:
            print(f"🔊 {prompt_cue}")
            speak(prompt_cue, wait=True)
            try:
                heard_info = listen_with_cues(seconds=seconds, auto_stop=auto_stop, on_recorded=_on_recorded, start_timeout_sec=12, languages=lang.stt_languages())
            except KeyboardInterrupt:
                print()
                break
            except Exception as e:
                ui_warn(f"microphone issue: {e}")
                if once:
                    break
                if sys.stdin.isatty() and input("  press [Enter] to retry listening, or type q to exit voice mode: ").strip().lower() == "q":
                    break
                prompt_cue = "I started listening again."
                continue
            heard = heard_info.get("text", "")
            tone = heard_info.get("tone", "")
            if not heard:
                print("  (no clear speech detected — try speaking closer to the mic, or check /doctor)")
                if once:
                    break
                prompt_cue = "I am watching the camera and listening." if use_cam else "I started listening again."
                continue
            print("🎙️  you:", heard)
            if tone:
                print("  🎭 voice cues:", tone)
            if heard.strip().lower().rstrip(".!?") in ("stop", "exit", "quit", "bye", "goodbye", "stop listening"):
                speak("Goodbye.", wait=True)
                break
            ack_cue = "Voice and camera received, working on your request." if use_cam else "Voice received, working on your request."
            print(f"🔊 {ack_cue}")
            speak(ack_cue, wait=False)
            obs = ""
            cam_active = use_cam or service.wants_camera(heard)
            if cam_active:
                if not use_cam and service.is_bare_camera_open(heard):
                    print("📷 Opening camera — I can see you. Speak your order now.")
                    speak("Camera is open and I can see you. Speak your order now.", wait=True)
                    try: follow = listen_with_cues(seconds=seconds, auto_stop=auto_stop, on_recorded=_on_recorded, languages=lang.stt_languages())
                    except Exception as e:
                        ui_warn(f"microphone: {e}"); follow = {}
                    if follow.get("text"):
                        heard = follow["text"]
                        tone = follow.get("tone", "") or tone
                try:
                    obs = _capture_camera_note(heard)
                except Exception as e:
                    ui_warn(f"camera skipped: {e}")
            task = _build_multimodal_prompt(heard, cam_obs=obs, voice_tone=tone)
            ui_ack()
            reply = _run_sync_task(task, msgs, raw_prompt=heard)
            wait_speaking()
            ui_answer(reply)
            _confirm_responded(speak_reply=True, reply=reply, force_speak=True)
            if once:
                break
            prompt_cue = "I am watching the camera and started listening." if use_cam else "I started listening."
    finally:
        stop_speaking()
        CFG["speak"] = prev_speak
        print("🎙️  voice mode OFF")


def _voice_command(line, msgs):
    parts = line.split()[1:]
    use_cam = "--cam" in parts or "--camera" in parts
    auto_stop = "--manual" not in parts      # default: end-of-speech detection; --manual = press Enter to finish
    once = "--once" in parts
    sec_vals = [int(p) for p in parts if p.isdigit()]
    _voice_loop(msgs, use_cam=use_cam, seconds=sec_vals[0] if sec_vals else 0, auto_stop=auto_stop, once=once)


def repl(start_voice=False, voice_cam=False):
    splash()
    hist = Path.home() / ".agent_history"
    try: readline.read_history_file(hist)
    except Exception: pass
    msgs = [{"role": "system", "content": ORCH.system}]
    ui_banner()
    if start_voice:
        _voice_loop(msgs, use_cam=voice_cam)
    while True:
        try: line = ui_prompt().strip()
        except (EOFError, KeyboardInterrupt): print(); break
        if not line: continue
        try:
            if line in ("/exit", "/quit", "exit"): break
            msgs, handled = _handle_command(line, msgs)
            if not handled: msgs = _run_task(line, msgs)
        except KeyboardInterrupt: ui_warn("interrupted")
        except Exception as e: ui_error(e)
    try: readline.write_history_file(hist)
    except Exception: pass


def _fit_context():
    from . import ollama_ctx  # pylint: disable=import-outside-toplevel
    msg = ollama_ctx.ensure()
    if msg: print("  " + msg)


def main():
    ap = argparse.ArgumentParser(description="Local multi-agent assistant")
    ap.add_argument("task", nargs="*", help="one-shot task (omit for interactive mode)")
    ap.add_argument("-w", "--workspace", default=".")
    ap.add_argument("-y", "--yes", action="store_true", help="auto-approve shell commands and deletes")
    ap.add_argument("-m", "--model", help="model to use (see /model)")
    ap.add_argument("--speak", action="store_true", help="speak replies aloud")
    ap.add_argument("--camera", action="store_true", help="attach a live camera snapshot")
    ap.add_argument("--voice", action="store_true", help="start in hands-free voice conversation mode")
    ap.add_argument("--service", "--daemon", action="store_true", dest="service", help="run always-on wake-word ('alf'/'alfi') voice & camera service")
    a = ap.parse_args()
    set_root(Path(a.workspace).expanduser().resolve()); ROOT.mkdir(parents=True, exist_ok=True); CFG["yes"] = a.yes
    if a.speak: CFG["speak"] = True
    if a.model: _settings_use(a.model)
    _fit_context()
    if a.service:
        service.run_service(use_cam=a.camera, foreground=True)
        return
    if a.task:
        _raw = " ".join(a.task)
        _t = _build_multimodal_prompt(_raw, cam_obs=_capture_camera_note(_raw)) if a.camera else _raw
        _n = preflight(_raw)
        if _n is None: sys.exit("cancelled")
        reply = tasks.run(_t + _n, _raw)
        print(reply)
        if a.camera:
            _confirm_responded(speak_reply=True, reply=reply)
        elif CFG["speak"]:
            speak(reply, wait=True)
    else: repl(start_voice=a.voice, voice_cam=a.camera)
