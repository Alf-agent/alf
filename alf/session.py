"""Concurrent prompts. Enter queues a prompt; Ctrl+J or "+ text" attaches it to the running task."""
import builtins
import itertools
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from . import cognition, core, models, runner, tasks
from .agents import ORCH
from .cognition import UIS, _emit, ui_answer, ui_error
from .core import CFG, REG
from .media import speak

ATTACH_MARK = "\x1e"   # a line that starts with this character is an attach (a terminal key mapping can send it)
ATTACH_NOTE = "[The user added this while you were working on the task. Take it into account, adjust your plan and deliverables, and mention it in your final summary]\n"
COMMANDS = core.__dict__.setdefault("COMMANDS", {})

_Q = queue.Queue()
_LOCK = threading.RLock()
_ids = itertools.count(1)
STATE = {"job": None, "workers": [], "running": {}, "questions": [], "t0": 0.0, "attach_key": False}   # job = the newest running task
CFG.setdefault("parallel_tasks", 3)   # requests that run at the same time; more wait in the queue
_CUR = threading.local()              # the job of the current worker thread


def _cur():
    return getattr(_CUR, "job", None)
RECENT = []        # earlier tasks of this session: id (= task session id), request, outcome, summary
ORCH.system += (" Every user message is a NEW request. Never continue, retry or finish an earlier task unless the message says so or starts with [Follow-up to task #N]; "
                "then work on that task only. If a request is unclear or could mean several things, ask the user with ask_user before acting. "
                "Do not call create_skill or save memories unless the user asked for it.")
_real_input = builtins.input
_real_ui_input = cognition.ui_input
_ORIGINALS = {}


class Cancelled(KeyboardInterrupt):  # pylint: disable=too-few-public-methods
    pass

class Job:  # pylint: disable=too-few-public-methods
    def __init__(self, kind, text, line="", agent="", session=None):
        self.id, self.kind, self.text, self.line, self.agent, self.dropped = next(_ids), kind, text, line or text, agent, False
        self.session = session      # an existing task session to continue (explicit follow-up), else a new one is created
        self.sid = session.id if session is not None else self.id
        self.cancel, self.attach, self.t0 = threading.Event(), [], 0.0


def _say(text, style="grey62"):
    for ln in str(text).splitlines() or [""]: _emit(("  " + ln, style))

def _brief(job): return (job.line if job.kind == "task" else f"@{job.agent} {job.text}").replace("\n", " ")[:70]


# ---------------------------------------------------------------- the worker thread
def _worker():
    while True:
        job = _Q.get()
        if job.dropped: continue
        _CUR.job, job.t0 = job, time.time()
        with _LOCK: STATE["running"][job.id] = job; STATE["job"], STATE["t0"] = job, job.t0
        out, outcome = "", "finished"
        try:
            if job.kind == "delegate": out = REG["delegate"]["fn"](job.agent, job.text)
            else: out = tasks.run(job.text, job.line, session=job.session, sid=job.id)   # its own session: nothing of another task leaks in
            _say(f"task #{job.id} finished: {_brief(job)}", "grey62"); ui_answer(out)
            if CFG.get("speak"): speak(str(out))
        except KeyboardInterrupt: outcome = "cancelled"; _say(f"⏹ task #{job.id} cancelled", "yellow")
        except Exception as e: outcome, out = "error", f"{type(e).__name__}: {e}"; ui_error(f"task #{job.id}: {type(e).__name__}: {e}")
        finally:
            _remember(job, outcome, out)
            _CUR.job = None
            with _LOCK:
                STATE["running"].pop(job.id, None)
                rest = list(STATE["running"].values())
                STATE["job"] = rest[-1] if rest else None
                if rest: STATE["t0"] = rest[-1].t0
                late, job.attach = job.attach, []
            for t in late:
                nxt = Job("task", t); _Q.put(nxt); _say(f"📎 the note arrived after the last step, so it runs as task #{nxt.id}")
            if not _Q.empty(): _say(f"▶ next: #{_Q.queue[0].id} {_brief(_Q.queue[0])}")

def _remember(job, outcome, out):
    if job.kind != "task": return
    sess = tasks.get(job.sid)
    with _LOCK:
        for r in [r for r in RECENT if r["id"] == job.sid]: RECENT.remove(r)
        _remember_add(job, sess, outcome, out)


def _remember_add(job, sess, outcome, out):
    RECENT.append({"id": job.sid, "request": sess.request[:200] if sess else job.line.replace("\n", " ").strip()[:200], "outcome": outcome, "summary": str(out).replace("\n", " ").strip()[:160]})
    del RECENT[:-8]

FOLLOWUP = re.compile(r"^(did|have|has|was|were|is)\s+(you|it|that|this|they)\b|\b(again|continue|retry|resume|still|same|previous|earlier|fixed|fix it|do it|that one|the last one|any luck|what happened|go on|keep going|try again|as before)\b|^(and|also|but|so|then|ok|okay|yes|no|now)\b|\b(it|that|this|them|those|these)\b", re.I)

def _vague(line):
    """A short message that points back at something ('did you fix it?', 'continue', 'add tests for it'). It carries no task details of its own."""
    words = line.split()
    return 0 < len(words) <= 8 and not line.lstrip().startswith(("/", "@")) and bool(FOLLOWUP.search(line)) and not re.search(r"[/\\~]|\w\.\w{1,5}\b", line)

def _resolve_followup(content, line):
    """Ask which earlier task a vague message means (or whether it is new) instead of guessing.
    Returns (content, line, session): session is the earlier task's session to continue, or None for a new task. None = cancel."""
    if not CFG.get("ask_followup", True) or not RECENT or not _vague(line): return content, line, None
    cand = RECENT[-3:][::-1]
    _say(f'❓ "{line.strip()[:70]}" sounds like a follow-up. Which task does it refer to?', "bold yellow")
    for i, r in enumerate(cand, 1): _say(f"   {i}) #{r['id']} {r['request'][:60]}   [{r['outcome']}: {r['summary'][:50]}]")
    _say("   n) a new, unrelated request      c) cancel")
    for _ in range(3):
        ans = _real_input(f"   choose 1-{len(cand)}, n or c: ").strip().lower()
        if ans == "c": return None
        if ans == "n":
            text = _real_input("   describe the new request (Enter cancels): ").strip()
            return (text, text, None) if text else None
        if ans.isdigit() and 1 <= int(ans) <= len(cand):
            r = cand[int(ans) - 1]
            sess = tasks.get(r["id"])
            if sess is not None:          # continue that task's own conversation, and only that one
                return f"[Follow-up to task #{r['id']}] {content}", f"{r['request']} (follow-up: {line.strip()})", sess
            ctx = (f"[Follow-up to task #{r['id']}]\nEarlier request: {r['request']}\nWhat happened: {r['outcome']}: {r['summary']}\n"
                   "The message below is about THAT task only. Do not touch any other earlier task.\n\n")
            return ctx + content, f"{r['request']} (follow-up: {line.strip()})", None
    return None

def _enqueue(job):
    n = max(1, int(CFG.get("parallel_tasks", 3) or 1))
    STATE["workers"] = [w for w in STATE["workers"] if w.is_alive()]
    while len(STATE["workers"]) < n:
        w = threading.Thread(target=_worker, daemon=True, name=f"alf-worker-{len(STATE['workers']) + 1}"); w.start(); STATE["workers"].append(w)
    with _LOCK: busy = list(STATE["running"].values())
    free = n - len(busy) - _Q.qsize()
    _Q.put(job)
    if free > 0:
        also = ", ".join(f"#{j.id}" for j in busy)
        _say(f"▶ got it — started #{job.id}" + (f" (still working on {also} in parallel)" if also else ""))
    else:
        _say(f"⏸ queued #{job.id}: {n} tasks are already running; it starts when one finishes. /queue shows the list")
    return ""


# ---------------------------------------------------------------- hooks: cancel, attachments, questions
def _pre_call(agent, kw):
    job = _cur()
    if job is None: return
    if job.cancel.is_set(): raise Cancelled()
    if agent is None or agent.name == "orchestrator":
        with _LOCK: texts, job.attach = job.attach, []
        for t in texts:
            kw["messages"].append({"role": "user", "content": ATTACH_NOTE + t}); _say(f"📎 the orchestrator received: {t[:80]}")
models.PRE_CALL.append(_pre_call)

def _ask(real, prompt):
    """A question from the worker thread is answered at the main prompt, so two prompts never fight over the terminal."""
    job = _cur()
    if job is None: return real(prompt)
    ev, box = threading.Event(), {}
    with _LOCK:
        STATE["questions"].append((ev, box, job.id)); several = len(STATE["questions"]) > 1
    how = f"start your answer with #{job.id} (several tasks are waiting), e.g. '#{job.id} y'" if several else "type it at the prompt and press Enter"
    _say(f"⏳ task #{job.id} needs your answer — {how}: {str(prompt).strip()}", "bold yellow")
    while not ev.wait(0.2):
        if job.cancel.is_set(): raise Cancelled()
    return box["a"]

builtins.input = lambda prompt="": _ask(_real_input, prompt)
cognition.ui_input = lambda prompt: _ask(_real_ui_input, prompt)
try:
    from . import fs
    if hasattr(fs, "ui_input"): fs.ui_input = cognition.ui_input
except Exception: pass
runner._thinking = lambda fn, agent: fn()      # pylint: disable=protected-access
_orig_ui_tool = runner.ui_tool


def _ui_tool(indent, agent, name, args):       # runs right before every tool call: a cancel takes effect between tool calls too
    job = _cur()
    if job is not None and job.cancel.is_set(): raise Cancelled()
    return _orig_ui_tool(indent, agent, name, args)
runner.ui_tool = _ui_tool

# ---------------------------------------------------------------- the prompt: Ctrl+J / + attach
def _install_keys():
    """Same prompt as cognition.ui_prompt (history, Esc+Enter = new line) plus Ctrl+J = attach to the running task."""
    try:
        from prompt_toolkit.input.ansi_escape_sequences import ANSI_SEQUENCES  # pylint: disable=import-outside-toplevel
        from prompt_toolkit.keys import Keys  # pylint: disable=import-outside-toplevel
        for seq in ("\x1b[13;5u", "\x1b[27;5;13~"): ANSI_SEQUENCES[seq] = Keys.ControlJ     # Ctrl+Enter, if your terminal reports it
        for seq in ("\x1b[13;2u", "\x1b[27;2;13~"): ANSI_SEQUENCES[seq] = (Keys.Escape, Keys.ControlM)   # Shift+Enter, if your terminal reports it = Esc, Enter = new line
    except Exception: pass
    if not cognition._PT and sys.stdin.isatty() and not STATE.get("warned_pt"):  # pylint: disable=protected-access
        STATE["warned_pt"] = True; _say("⚠ " + _NO_PT, "yellow")
    if not (cognition._PT and sys.stdin.isatty()) or UIS.get("session") is not None:  # pylint: disable=protected-access
        return
    kb = cognition.KeyBindings()
    @kb.add("escape", "enter")
    def _newline(event): event.current_buffer.insert_text("\n")
    @kb.add("c-j")
    def _attach_key(event): STATE["attach_key"] = True; event.current_buffer.validate_and_handle()
    UIS["session"] = cognition.PromptSession(history=cognition.FileHistory(str(Path.home() / ".agent_history_pt")), key_bindings=kb, multiline=False)

def _attach(text):
    if not text: return ""
    job = STATE["job"]
    if job is None: return text                    # nothing is running: it is a normal prompt
    with _LOCK: job.attach.append(text)
    _say(f"📎 attached to task #{job.id} (the newest running task); the orchestrator reads it before its next step")
    return ""

def _read_prompt_line():
    try:
        from prompt_toolkit.patch_stdout import patch_stdout  # pylint: disable=import-outside-toplevel
        with patch_stdout(raw=True): return _ORIGINALS["prompt"]()
    except ImportError:
        return _ORIGINALS["prompt"]()


def _cancel_running_prompt():
    job = STATE["job"]
    if job is None or job.cancel.is_set(): return False
    job.cancel.set(); _say(f"⏹ cancelling task #{job.id} at its next step (press Ctrl+C again to quit; /cancel <n> stops another)", "yellow")
    return True


def _process_prompt_line(line):
    with _LOCK:
        pending, qs = None, STATE["questions"]
        tagged = re.match(r"^\s*#(\d+)\s*(.*)$", line, re.S)
        if tagged and any(q[2] == int(tagged.group(1)) for q in qs):      # "#3 y" answers task #3, whatever the order
            pending = next(q for q in qs if q[2] == int(tagged.group(1))); qs.remove(pending); line = tagged.group(2)
        elif len(qs) == 1:
            pending = qs.pop(0)
        elif len(qs) > 1:                                                  # never guess which task a bare "y" is meant for
            _say("several tasks are waiting for an answer: " + ", ".join(f"#{q[2]}" for q in qs) + " — start with the task number, e.g. "
                 f"'#{qs[0][2]} y'", "yellow")
            return ""
    if pending:
        STATE["attach_key"] = False; pending[1]["a"] = line; pending[0].set()
        return ""
    if STATE["attach_key"]:
        STATE["attach_key"] = False
        return _attach(line.strip())
    stripped = line.lstrip(" \t")                 # note: str.strip() would also remove the marker character
    if stripped.startswith(ATTACH_MARK) or re.match(r"^\+(\s|$)", stripped):
        return _attach(stripped.lstrip(ATTACH_MARK).lstrip("+").strip())
    return line


def _prompt():
    _install_keys()
    while True:
        try:
            line = _read_prompt_line()
        except KeyboardInterrupt:
            if not _cancel_running_prompt(): raise
            continue
        return _process_prompt_line(line)


# ---------------------------------------------------------------- what the REPL calls
def submit(_agent, msgs, line):
    """Replaces think_act_reflect in the REPL: queue the prompt instead of blocking."""
    last = msgs[-1] if msgs and msgs[-1].get("role") == "user" else None
    content = last["content"] if last else line
    if last: msgs.pop()                    # the conversation lives in the task's own session (alf.tasks)
    res = _resolve_followup(content, line)
    if res is None: _say("cancelled", "yellow"); return ""
    content, line, sess = res
    if sess is None and not line.lstrip().startswith(("/", "@")):
        try:
            from . import browser  # pylint: disable=import-outside-toplevel
            quick = browser.try_quick(line)
            if quick is None:
                from . import system  # pylint: disable=import-outside-toplevel
                quick = system.try_quick(line)
        except Exception as e: quick = f"⛔ browser: {type(e).__name__}: {e}"
        if quick is not None: ui_answer(quick); return ""       # instant, even while another task is running
    hint = models.prepare(line)
    if hint is None: _say("cancelled", "yellow"); return ""
    return _enqueue(Job("task", content + hint, line, session=sess))

def submit_delegate(name, task):
    if name in models.PRESETS or name in models.ALIASES:
        agent = models.ensure(models.ALIASES.get(name, name))
        if not agent: _say("cancelled", "yellow"); return ""
        name = agent
    return _enqueue(Job("delegate", task, agent=name))

_SETUP = {
    "iterm": "iTerm2: Settings > Profiles > Keys > Key Mappings > + > press Shift+Return > Action: Send Hex Code > 0x1b 0x0d",
    "ghostty": "Ghostty: add this line to the config file:   keybind = shift+enter=text:\\x1b\\r",
    "kitty": "kitty: add this line to kitty.conf:   map shift+enter send_text all \\x1b\\r",
    "wezterm": 'WezTerm: add to the keys table in wezterm.lua:   { key = "Enter", mods = "SHIFT", action = wezterm.action.SendString("\\x1b\\r") }',
    "vscode": 'VS Code: add to keybindings.json:   { "key": "shift+enter", "command": "workbench.action.terminal.sendSequence", "args": { "text": "\\u001b\\r" }, "when": "terminalFocus" }',
    "apple": "Terminal.app cannot remap Shift+Return. Turn on Settings > Profiles > Keyboard > 'Use Option as Meta key', then press Option+Enter for a new line.",
    "other": "Map Shift+Enter in your terminal so that it sends Esc followed by Enter (bytes 0x1b 0x0d).",
}

def _terminal():
    tp, term = os.environ.get("TERM_PROGRAM", ""), os.environ.get("TERM", "")
    known_terminals = {"iTerm.app": "iterm", "Apple_Terminal": "apple", "vscode": "vscode"}
    if tp in known_terminals: return known_terminals[tp]
    if tp.lower() == "ghostty" or "ghostty" in term: return "ghostty"
    if tp == "WezTerm": return "wezterm"
    if "kitty" in term or os.environ.get("KITTY_WINDOW_ID"): return "kitty"
    return "other"

_NO_PT = "prompt_toolkit is not installed, so Shift+Enter, Esc+Enter and Ctrl+J are unavailable (the prompt is a plain input line). Install it with:  pip install prompt_toolkit  (inside the same virtual environment), then restart Alf. '+ <text>' still attaches a note to the running task."

def _keys_cmd(arg):
    if not cognition._PT: print(_NO_PT); return  # pylint: disable=protected-access
    if arg == "test":
        from prompt_toolkit.application import Application, run_in_terminal  # pylint: disable=import-outside-toplevel
        from prompt_toolkit.key_binding import KeyBindings  # pylint: disable=import-outside-toplevel
        from prompt_toolkit.layout import Layout  # pylint: disable=import-outside-toplevel
        from prompt_toolkit.widgets import Label  # pylint: disable=import-outside-toplevel
        kb = KeyBindings()
        @kb.add("<any>")
        def _(event):
            keys = [k.key for k in event.key_sequence]
            run_in_terminal(lambda: print(keys, repr([k.data for k in event.key_sequence])))
            if keys == ["c-d"]: event.app.exit()
        Application(layout=Layout(Label("Press keys to see what your terminal sends (Ctrl+D quits)")), key_bindings=kb, full_screen=False).run()
        return
    print("Keys at the prompt:")
    print("  Enter                       send the prompt (queued if a task is running)")
    print("  Esc, then Enter             new line   (also Option+Enter when Option is set to Esc+)")
    print("  Shift+Enter                 new line   (works once your terminal sends Esc+Enter for it, see below)")
    print("  Ctrl+J  or  + <text>        attach the text to the running task")
    print("  pasted multi-line text      stays in one prompt; press Enter to send it")
    print("\nYour terminal (" + _terminal() + "):")
    print("  " + _SETUP[_terminal()])
    print("  Terminals send the same byte for Enter and Shift+Enter unless you map it like this.")
    print("  /keys test   shows what each key sends, to check the mapping (Ctrl+D quits)")
COMMANDS["/keys"] = _keys_cmd

EXTRA_HELP = ("\n  Enter while a task runs  it starts in parallel (up to parallel_tasks, default 3); more wait in the queue"
              "\n  Ctrl+J  or  + <text>     attach <text> to the RUNNING task (the orchestrator reads it before its next step)"
              "\n  Shift+Enter / Esc,Enter  new line in the prompt      /keys  shows how to set up Shift+Enter in your terminal"
              "\n  /tasks [id]              every request runs in its own task session; list them / show one"
              "\n  /queue  /cancel [n|all]  show running/queued tasks / stop the newest (or Ctrl+C), task n, or all"
              "\n  use <model> to ...       say it in a prompt, e.g. 'use gemini to create ...' (models come from /model)"
              "\n  /plugins  /mcp           plugins and MCP tool servers")

def _queue_command(_arg):
    with _LOCK: running = list(STATE["running"].values())
    for job in running: print(f"running: #{job.id} {_brief(job)}  ({int(time.time() - job.t0)}s)")
    if not running: print("running: nothing")
    for queued in list(_Q.queue):
        if not queued.dropped: print(f"queued:  #{queued.id} {_brief(queued)}")
    return True


def _cancel_command(arg):
    with _LOCK: running = dict(STATE["running"])
    if arg.isdigit() and int(arg) in running:
        running[int(arg)].cancel.set(); print(f"⏹ cancelling task #{arg} at its next step")
        return
    if arg.isdigit():
        for queued in list(_Q.queue):
            if queued.id == int(arg):
                queued.dropped = True; print(f"removed #{queued.id} from the queue")
                return
        print("no queued task with that number")
        return
    if arg == "all":
        for queued in list(_Q.queue): queued.dropped = True
    targets = list(running.values()) if arg == "all" else ([STATE["job"]] if STATE["job"] is not None else [])
    for job in targets: job.cancel.set()
    if targets: print("⏹ cancelling " + ", ".join(f"#{j.id}" for j in targets) + " at the next step")
    elif arg != "all": print("nothing is running")


def _attach_command(arg):
    text = _attach(arg)
    if text: print("nothing is running, so this is a normal prompt:", text)
    return True


def _reset_or_workspace_command(cmd, _arg):
    if STATE["job"] is not None or not _Q.empty():
        print(f"{cmd} is not possible while tasks are running or queued. Use /cancel all first.")
        return True
    if cmd == "/reset":
        tasks.clear(); RECENT.clear()
        return False
    return None


_COMMAND_HANDLERS = {"/queue": _queue_command, "/cancel": _cancel_command, "/attach": _attach_command, "/tasks": tasks.tasks_command}


def _command(line):
    if not line.startswith("/"): return _ORIGINALS["cog"](line)
    if line.strip() == "/help": print(_cli.HELP + EXTRA_HELP); return True
    cmd, _, arg = line.partition(" "); arg = arg.strip()
    handler = _COMMAND_HANDLERS.get(cmd)
    if handler: return handler(arg) or cmd == "/cancel"
    if cmd in ("/reset", "/ws"):
        result = _reset_or_workspace_command(cmd, arg)
        if result is not None: return result
    if cmd in COMMANDS:
        try: COMMANDS[cmd](arg)
        except Exception as error: print(f"❌ {cmd}: {type(error).__name__}: {error}")
        return True
    return _ORIGINALS["cog"](line)

_cli = sys.modules.get(__package__ + ".cli")
_PNAME = "ui_prompt" if _cli is not None and hasattr(_cli, "ui_prompt") else "_boxed_input"
_missing = []
for _name in (_PNAME, "_cog_command", "think_act_reflect", "delegate"):
    if _cli is None or not hasattr(_cli, _name): _missing.append(_name)
if _missing: print("⚠ session: concurrent prompts are disabled because alf.cli has no " + ", ".join(_missing) + " (send me alf/cli.py to adapt it)")
else:
    _ORIGINALS.update(prompt=getattr(_cli, _PNAME), cog=_cli._cog_command)  # pylint: disable=protected-access
    setattr(_cli, _PNAME, _prompt)
    _cli.think_act_reflect, _cli.delegate = submit, submit_delegate
    setattr(_cli, "_cog_command", _command)
