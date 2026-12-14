"""Concurrent prompts. Enter queues a prompt; Ctrl+J or "+ text" attaches it to the running task."""
import builtins
import itertools
import queue
import re
import sys
import threading
import time
from pathlib import Path
from . import cognition, core, models, runner
from .agents import ORCH
from .cognition import UIS, _emit, ui_answer, ui_error
from .core import CFG, REG
from .media import speak
from .reasoning import think_act_reflect as _tar

ATTACH_MARK = "\x1e"   # a line that starts with this character is an attach (a terminal key mapping can send it)
ATTACH_NOTE = "[The user added this while you were working on the task. Take it into account, adjust your plan and deliverables, and mention it in your final summary]\n"
COMMANDS = core.__dict__.setdefault("COMMANDS", {})

_Q = queue.Queue()
_LOCK = threading.RLock()
_ids = itertools.count(1)
STATE = {"job": None, "worker": None, "attach": [], "questions": [], "cancel": threading.Event(), "t0": 0.0, "attach_key": False}
HISTORY = [{"role": "system", "content": ORCH.system}]
_real_input = builtins.input
_real_ui_input = cognition.ui_input


class Cancelled(KeyboardInterrupt):
    pass

class Job:
    def __init__(self, kind, text, line="", agent=""):
        self.id, self.kind, self.text, self.line, self.agent, self.dropped = next(_ids), kind, text, line or text, agent, False


def _say(text, style="grey62"):
    for ln in str(text).splitlines() or [""]: _emit(("  " + ln, style))

def _brief(job): return (job.line if job.kind == "task" else f"@{job.agent} {job.text}").replace("\n", " ")[:70]


# ---------------------------------------------------------------- the worker thread
def _worker():
    while True:
        job = _Q.get()
        if job.dropped: continue
        STATE["job"], STATE["t0"] = job, time.time(); STATE["cancel"].clear()
        try:
            HISTORY[0]["content"] = ORCH.system
            if job.kind == "delegate": out = REG["delegate"]["fn"](job.agent, job.text)
            else:
                HISTORY.append({"role": "user", "content": job.text}); out = _tar(ORCH, HISTORY, job.line)
            _say(f"task #{job.id} finished: {_brief(job)}", "bold green"); ui_answer(out)
            if CFG.get("speak"): speak(str(out))
        except KeyboardInterrupt: _say(f"⏹ task #{job.id} cancelled", "yellow")
        except Exception as e: ui_error(f"task #{job.id}: {type(e).__name__}: {e}")
        finally:
            STATE["job"] = None
            with _LOCK: late, STATE["attach"] = STATE["attach"], []
            for t in late:
                nxt = Job("task", t); _Q.put(nxt); _say(f"📎 the note arrived after the last step, so it runs next as task #{nxt.id}")
            if not _Q.empty(): _say(f"▶ next: #{_Q.queue[0].id} {_brief(_Q.queue[0])}")

def _enqueue(job):
    if STATE["worker"] is None or not STATE["worker"].is_alive():
        STATE["worker"] = threading.Thread(target=_worker, daemon=True, name="alf-worker"); STATE["worker"].start()
    ahead = _Q.qsize() + (1 if STATE["job"] else 0)
    _Q.put(job)
    _say(f"▶ started #{job.id}" if ahead == 0 else f"⏸ queued #{job.id} (position {ahead}); it starts automatically when the current task finishes. /queue shows the list")
    return ""


# ---------------------------------------------------------------- hooks: cancel, attachments, questions
def _pre_call(agent, kw):
    if threading.current_thread() is not STATE["worker"]: return
    if STATE["cancel"].is_set(): raise Cancelled()
    if agent is None or agent.name == "orchestrator":
        with _LOCK: texts, STATE["attach"] = STATE["attach"], []
        for t in texts:
            kw["messages"].append({"role": "user", "content": ATTACH_NOTE + t}); _say(f"📎 the orchestrator received: {t[:80]}")
models.PRE_CALL.append(_pre_call)

def _ask(real, prompt):
    """A question from the worker thread is answered at the main prompt, so two prompts never fight over the terminal."""
    if threading.current_thread() is not STATE["worker"]: return real(prompt)
    ev, box = threading.Event(), {}
    with _LOCK: STATE["questions"].append((ev, box))
    _say(f"⏳ task #{STATE['job'].id if STATE['job'] else '?'} needs your answer. Type it at the prompt and press Enter: {str(prompt).strip()}", "bold yellow")
    while not ev.wait(0.2):
        if STATE["cancel"].is_set(): raise Cancelled()
    return box["a"]

builtins.input = lambda prompt="": _ask(_real_input, prompt)
cognition.ui_input = lambda prompt: _ask(_real_ui_input, prompt)
try:
    from . import fs
    if hasattr(fs, "ui_input"): fs.ui_input = cognition.ui_input
except Exception: pass
runner._thinking = lambda fn, agent: fn()      # a spinner would fight with the prompt that stays open while tasks run


# ---------------------------------------------------------------- the prompt: Ctrl+J / + attach
def _install_keys():
    """Same prompt as cognition.ui_prompt (history, Esc+Enter = new line) plus Ctrl+J = attach to the running task."""
    try:
        from prompt_toolkit.input.ansi_escape_sequences import ANSI_SEQUENCES
        from prompt_toolkit.keys import Keys
        for seq in ("\x1b[13;5u", "\x1b[27;5;13~"): ANSI_SEQUENCES[seq] = Keys.ControlJ     # Ctrl+Enter, if your terminal reports it
    except Exception: pass
    if not (cognition._PT and sys.stdin.isatty()) or UIS.get("session") is not None: return
    kb = cognition.KeyBindings()
    @kb.add("escape", "enter")
    def _newline(event): event.current_buffer.insert_text("\n")
    @kb.add("c-j")
    def _attach_key(event): STATE["attach_key"] = True; event.current_buffer.validate_and_handle()
    UIS["session"] = cognition.PromptSession(history=cognition.FileHistory(str(Path.home() / ".agent_history_pt")), key_bindings=kb, multiline=False)

def _attach(text):
    if not text: return ""
    if STATE["job"] is None: return text           # nothing is running: it is a normal prompt
    with _LOCK: STATE["attach"].append(text)
    _say(f"📎 attached to task #{STATE['job'].id}; the orchestrator reads it before its next step")
    return ""

def _prompt():
    _install_keys()
    while True:
        try:
            try:
                from prompt_toolkit.patch_stdout import patch_stdout
                with patch_stdout(raw=True): line = _orig_prompt()
            except ImportError: line = _orig_prompt()
        except KeyboardInterrupt:
            if STATE["job"] is not None and not STATE["cancel"].is_set():
                STATE["cancel"].set(); _say("⏹ cancelling the running task at its next step (press Ctrl+C again to quit)", "yellow"); continue
            raise
        with _LOCK: pending = STATE["questions"].pop(0) if STATE["questions"] else None
        if pending: STATE["attach_key"] = False; pending[1]["a"] = line; pending[0].set(); return ""
        if STATE["attach_key"]: STATE["attach_key"] = False; return _attach(line.strip())
        s = line.lstrip(" \t")                 # note: str.strip() would also remove the marker character
        if s.startswith(ATTACH_MARK) or re.match(r"^\+(\s|$)", s): return _attach(s.lstrip(ATTACH_MARK).lstrip("+").strip())
        return line


# ---------------------------------------------------------------- what the REPL calls
def submit(agent, msgs, line):
    """Replaces think_act_reflect in the REPL: queue the prompt instead of blocking."""
    last = msgs[-1] if msgs and msgs[-1].get("role") == "user" else None
    content = last["content"] if last else line
    if last: msgs.pop()                    # the conversation lives in HISTORY, owned by the worker
    hint = models.prepare(line)
    if hint is None: _say("cancelled", "yellow"); return ""
    return _enqueue(Job("task", content + hint, line))

def submit_delegate(name, task):
    if name in models.PRESETS or name in models.ALIASES:
        agent = models.ensure(models.ALIASES.get(name, name))
        if not agent: _say("cancelled", "yellow"); return ""
        name = agent
    return _enqueue(Job("delegate", task, agent=name))

EXTRA_HELP = ("\n  Enter while a task runs  queue the prompt; it starts automatically afterwards"
              "\n  Ctrl+J  or  + <text>     attach <text> to the RUNNING task (the orchestrator reads it before its next step)"
              "\n  /queue  /cancel [n|all]  show the queue / stop the running task (or Ctrl+C) / drop queued task n"
              "\n  use <model> to ...       say it in a prompt, e.g. 'use gemini to create ...' (models come from /model)"
              "\n  /plugins  /mcp           plugins and MCP tool servers")

def _command(line):
    if not line.startswith("/"): return _orig_cog(line)
    if line.strip() == "/help": print(_cli.HELP + EXTRA_HELP); return True
    cmd, _, arg = line.partition(" "); arg = arg.strip()
    if cmd == "/queue":
        job = STATE["job"]
        print(f"running: #{job.id} {_brief(job)}  ({int(time.time() - STATE['t0'])}s)" if job else "running: nothing")
        for j in list(_Q.queue):
            if not j.dropped: print(f"queued:  #{j.id} {_brief(j)}")
        return True
    if cmd == "/cancel":
        if arg.isdigit():
            for j in list(_Q.queue):
                if j.id == int(arg): j.dropped = True; print(f"removed #{j.id} from the queue"); return True
            print("no queued task with that number"); return True
        if arg == "all":
            for j in list(_Q.queue): j.dropped = True
        if STATE["job"] is not None: STATE["cancel"].set(); print("⏹ cancelling the running task at its next step")
        elif arg != "all": print("nothing is running")
        return True
    if cmd == "/attach":
        text = _attach(arg)
        if text: print("nothing is running, so this is a normal prompt:", text)
        return True
    if cmd in ("/reset", "/ws") and (STATE["job"] is not None or not _Q.empty()):
        print(f"{cmd} is not possible while tasks are running or queued. Use /cancel all first."); return True
    if cmd == "/reset": HISTORY[:] = HISTORY[:1]; return False
    if cmd in COMMANDS:
        try: COMMANDS[cmd](arg)
        except Exception as e: print(f"❌ {cmd}: {type(e).__name__}: {e}")
        return True
    return _orig_cog(line)

_cli = sys.modules.get(__package__ + ".cli")
_pname = "ui_prompt" if _cli is not None and hasattr(_cli, "ui_prompt") else "_boxed_input"
_missing = []
for _name in (_pname, "_cog_command", "think_act_reflect", "delegate"):
    if _cli is None or not hasattr(_cli, _name): _missing.append(_name)
if _missing: print("⚠ session: concurrent prompts are disabled because alf.cli has no " + ", ".join(_missing) + " (send me alf/cli.py to adapt it)")
else:
    _orig_prompt, _orig_cog = getattr(_cli, _pname), _cli._cog_command
    setattr(_cli, _pname, _prompt)
    _cli.think_act_reflect, _cli.delegate, _cli._cog_command = submit, submit_delegate, _command