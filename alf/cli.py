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
from .cognition import _cog_command, ui_ack, ui_answer, ui_banner, ui_error, ui_prompt, ui_warn
from .core import set_root, CFG, ROOT, client
from .deps import DEPS, PENDING, have, install_hint, install_package
from .fs import _ui_command
from .media import listen, speak
from .preflight import preflight
from .reasoning import think_act_reflect
from .runner import delegate
from .ui import splash
from .settings import handle_command as _settings_command, use_model_cli as _settings_use

for _m in ['deps', 'fs', 'web', 'docs', 'media', 'scene', 'music', 'agents', 'memory', 'reasoning', 'cognition', 'runner', 'preflight', 'ui', 'workdir', 'models', 'plugins', 'session']: importlib.import_module(__package__ + "." + _m)   # registers the tools without binding module names

def doctor():
    r = subprocess.run("ollama --version", shell=True, capture_output=True, text=True, check=False)
    print("ollama:", (r.stdout + r.stderr).strip() or "not found")
    missing = []
    for key, (_, pkg) in DEPS.items():
        ok = have(key); print(f"{pkg:18} {'ok' if ok else 'MISSING -> ' + install_hint(key)}")
        if not ok: missing.append(key)
    for b in ("say", "piper"): print(f"{b:18}", shutil.which(b) or "not found (TTS needs macOS say or piper)")
    pips = [DEPS[k][1] for k in missing if DEPS[k][0] == "pip" and k not in ("mlx_whisper", "faster_whisper")]
    if pips: print("\ninstall all missing Python packages at once:\n  " + " ".join([sys.executable, "-m", "pip", "install", *pips]) + "\n  or inside the agent: /install")
    print("note: STT needs only ONE of mlx-whisper (Apple Silicon) / faster-whisper")
    try:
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


HELP = """commands:
  <text>            task for the orchestrator (it picks the right sub-agents)
  @name <text>      talk to one sub-agent: @coder @tester @reviewer @researcher @writer @designer @downloader
  /tools            show which tools each agent has
  /install [name]   install missing dependencies (asks approval for each); no name = everything that was reported missing
  /listen [sec]     speak your task (microphone -> Whisper -> orchestrator), default 8 s
  /speak            toggle reading replies aloud
  /ws <path>        change workspace
  /model            list models; /model <name> switches (a new model asks for URL and token);  /model add|token|default|remove
  /settings         show settings; /settings set <key> <value> [--workspace]   (files: ~/.alf/settings.json, <workspace>/.alf/settings.json)
  /yes              toggle auto-approve (shell commands, deletes)
  /reset            clear orchestrator memory      /doctor   check dependencies
  /rtl auto|native|shape|off   Persian/Arabic display mode      /clear   clear screen
  /memory           show memory (working, episodic, semantic, skills); /memory add <fact> | forget <id> | clear <kind>
  /skills           list skills;  /skill new|add|show|delete|on|off <name>   (agent-made skills need your approval)
  /cog on|off       toggle think/act/reflect + memory
  /help   /exit"""


def _handle_primary_command(line, msgs):
    if _cog_command(line) or _ui_command(line) or _settings_command(line): return msgs, True
    if line == "/help": print(HELP); return msgs, True
    if line == "/splash": splash(); return msgs, True
    if line == "/doctor": doctor(); return msgs, True
    if line == "/reset": print("memory cleared"); return msgs[:1], True
    return msgs, False


def _handle_runtime_command(line, msgs):
    if line == "/yes":
        CFG["yes"] = not CFG["yes"]; print("auto-approve:", CFG["yes"]); return msgs, True
    if line.startswith("/install"):
        names = line.split()[1:] or sorted(PENDING)
        if not names: print("nothing pending. run /doctor to see what is missing")
        for name in names: print(install_package(name))
        return msgs, True
    if line == "/speak": CFG["speak"] = not CFG["speak"]; print("speak replies:", CFG["speak"]); return msgs, True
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


def _listen_command(line):
    if line.split()[0] != "/listen": return line
    parts = line.split()
    heard = listen(int(parts[1]) if len(parts) > 1 else 8)
    print("🎙️  heard:", heard)
    return heard


def repl():
    splash()
    hist = Path.home() / ".agent_history"
    try: readline.read_history_file(hist)
    except Exception: pass
    msgs = [{"role": "system", "content": ORCH.system}]
    ui_banner()
    while True:
        try: line = ui_prompt().strip()
        except (EOFError, KeyboardInterrupt): print(); break
        if not line: continue
        try:
            line = _listen_command(line)
            if not line: continue
            if line in ("/exit", "/quit", "exit"): break
            msgs, handled = _handle_command(line, msgs)
            if not handled: msgs = _run_task(line, msgs)
        except KeyboardInterrupt: ui_warn("interrupted")
        except Exception as e: ui_error(e)
    try: readline.write_history_file(hist)
    except Exception: pass


def main():
    ap = argparse.ArgumentParser(description="Local multi-agent assistant")
    ap.add_argument("task", nargs="*", help="one-shot task (omit for interactive mode)")
    ap.add_argument("-w", "--workspace", default=".")
    ap.add_argument("-y", "--yes", action="store_true", help="auto-approve shell commands and deletes")
    ap.add_argument("-m", "--model", help="model to use (see /model)")
    a = ap.parse_args()
    set_root(Path(a.workspace).expanduser().resolve()); ROOT.mkdir(parents=True, exist_ok=True); CFG["yes"] = a.yes
    if a.model: _settings_use(a.model)
    if a.task:
        _t = " ".join(a.task); _n = preflight(_t)
        if _n is None: sys.exit("cancelled")
        print(think_act_reflect(ORCH, [{"role": "system", "content": ORCH.system}, {"role": "user", "content": _t + _n}], _t))
    else: repl()
