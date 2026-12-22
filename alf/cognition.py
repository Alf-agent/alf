"""/memory, /skill and /cog commands and agent wiring."""
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from .agents import AGENTS, ORCH
from .core import CFG, ROOT  # pylint: disable=cyclic-import

# ---- user commands: /cog /skills /skill /memory
def _cog_command(line):
    if not line.startswith(("/cog", "/skill", "/memory")): return False
    cmd, *rest = line.split(None, 1); arg = " ".join(rest).strip()
    if cmd == "/cog":
        CFG["cognition"] = (arg != "off") if arg in ("on", "off") else not CFG["cognition"]; print("think/act/reflect + memory:", "ON" if CFG["cognition"] else "OFF")
    elif cmd == "/skills": _show_skills()
    elif cmd == "/skill": _skill_command(arg)
    else: _memory_command(arg)
    return True


def _show_skills():
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import list_skills  # pylint: disable=import-outside-toplevel
    print(list_skills())


def _skill_command(arg):
    sub, _, tail = arg.partition(" "); tail = tail.strip()
    handlers = {
        "new": _new_skill,
        "add": _add_skill,
        "show": _show_skill,
        "delete": _delete_skill,
        "on": _toggle_skill,
        "off": _toggle_skill,
    }
    handler = handlers.get(sub)
    if handler: handler(tail, sub)
    else: _skill_usage()


def _new_skill(tail, _sub):
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import _skill_save  # pylint: disable=import-outside-toplevel
    name = tail or input("skill name: ").strip()
    description = input("when should it be used (one line): ").strip()
    triggers = input("trigger words, comma separated (optional): ").strip()
    print("instructions (Markdown). Finish with a line containing only a dot:"); instructions = []
    while True:
        line = input("  ")
        if line.strip() == ".": break
        instructions.append(line)
    print(_skill_save(name, description, "\n".join(instructions), triggers, "user"))


def _add_skill(tail, _sub):
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import _skill_save  # pylint: disable=import-outside-toplevel
    bits = [bit.strip() for bit in tail.split("|")]
    print(_skill_save(*bits[:3], by="user") if len(bits) >= 3 else "usage: /skill add <name> | <when to use> | <instructions>")


def _show_skill(tail, _sub):
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import _skills, _slug  # pylint: disable=import-outside-toplevel
    skill = _skills().get(_slug(tail))
    print(f"{skill['path']}\n\n{skill['body']}" if skill else "no such skill")


def _delete_skill(tail, _sub):
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import MEM_DIR, _ask_yes, _skills, _slug  # pylint: disable=import-outside-toplevel
    skill = _skills().get(_slug(tail))
    if not skill: print("no such skill")
    elif (MEM_DIR / "skills").resolve() not in skill["path"].resolve().parents: print("this skill lives in the workspace; delete it by hand: " + str(skill["path"].parent))
    elif _ask_yes(f"delete skill {skill['name']}?"): shutil.rmtree(skill["path"].parent); print("deleted")


def _toggle_skill(tail, sub):
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import _ask_yes, _skills, _slug, is_workspace_skill, trust_skill  # pylint: disable=import-outside-toplevel
    skill = _skills().get(_slug(tail))
    if not skill: print("no such skill")
    elif is_workspace_skill(skill["path"]):            # a project's skill: review the whole file, then trust exactly this version
        if sub == "on":
            print(f"{skill['path']}\n" + skill["path"].read_text(encoding="utf-8"))
            if _ask_yes(f"trust and enable workspace skill {skill['name']} (exactly this content)?"):
                trust_skill(skill["path"]); print(f"skill {skill['name']}: on (trusted; any change to the file needs a new review)")
        else:
            print("workspace skills stay off unless you trust them; nothing to do")
    else:
        text = re.sub(r"^enabled:.*\n", "", skill["path"].read_text(encoding="utf-8"), flags=re.M)
        skill["path"].write_text(text.replace("\n---\n", f"\nenabled: {'true' if sub == 'on' else 'false'}\n---\n", 1), encoding="utf-8")
        print(f"skill {skill['name']}: {sub}")


def _skill_usage():
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import MEM_DIR, list_skills  # pylint: disable=import-outside-toplevel
    print(list_skills() + "\n\n/skill new <name> | add <name> | <when> | <how> | show <name> | delete <name> | on <name> | off <name>\n"
          "skills are folders with a SKILL.md in " + str(MEM_DIR / "skills") + " (or <workspace>/.agent/skills)")


def _memory_command(arg):
    sub, _, tail = arg.partition(" "); tail = tail.strip()
    if sub == "add": _add_memory(tail)
    elif sub == "forget": _forget_memory(tail)
    elif sub == "clear": _clear_memory(tail)
    else:
        _show_memory()


def _add_memory(tail):
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import _sem_add  # pylint: disable=import-outside-toplevel
    print(_sem_add(tail, "user", "user"))


def _forget_memory(tail):
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import forget  # pylint: disable=import-outside-toplevel
    print(forget(tail))


def _clear_memory(tail):
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import WM, _ask_yes, _mem_write  # pylint: disable=import-outside-toplevel
    if tail in ("semantic", "episodic", "all") and _ask_yes(f"erase {tail} memory?"):
        kinds = ("semantic", "episodic") if tail == "all" else (tail,)
        for kind in kinds: _mem_write(kind, [])
        print("cleared")
    elif tail == "working": WM.clear(); print("working memory cleared")
    else: print("usage: /memory clear semantic|episodic|working|all")


def _show_memory():
    # This lazy import avoids the memory -> cognition UI dependency cycle.
    from .memory import MEM_DIR, WM, _mem_read, _skills  # pylint: disable=import-outside-toplevel
    semantic, episodic = _mem_read("semantic"), _mem_read("episodic")
    print(f"think/act/reflect: {'ON' if CFG['cognition'] else 'OFF'} | memory dir: {MEM_DIR}")
    print(f"working: {WM.get('goal', '-')[:80]} | tools used: {len(WM.get('tools', []))} | errors: {len(WM.get('errors', []))}")
    print(f"semantic: {len(semantic)} facts | episodic: {len(episodic)} episodes | skills: {len(_skills())}")
    for item in semantic[-5:]: print(f"  fact {item['id']}: {item['text'][:100]}")
    for item in episodic[-5:]: print(f"  episode {item['id']} {item['ts']}: {item['request'][:70]} -> {item.get('verdict', '?')}")
    print("/memory add <fact> | forget <id> | clear semantic|episodic|working|all     /skills   /cog on|off")


_MEM_NOTE = (" Memory: your task may include a 'MEMORY CONTEXT' and a 'PLAN' section; use them. The skills listed there are the ONLY skills for this task: "
             "follow them, never combine them with other saved skills, and load another one with use_skill only when the request clearly needs it. "
             "Use recall only when the request explicitly refers to earlier work or preferences; never mix results of earlier tasks into this one.")

for _a in AGENTS.values(): _a.tools = list(_a.tools) + ["recall", "use_skill", "list_skills"]; _a.system += _MEM_NOTE

ORCH.tools = list(ORCH.tools) + ["recall", "use_skill", "list_skills", "remember", "forget", "create_skill"]

ORCH.system += (_MEM_NOTE + " For EVERY request: think first (goal, steps), act with tools, then check the result against the request. Save stable user facts or preferences with remember (never secrets). "
                "When you have worked out a multi-step procedure that is likely to recur, call create_skill (the user approves it).")

try:
    from rich.console import Console
    from rich.markdown import Markdown
    from rich.padding import Padding
    from rich.panel import Panel
    from rich.rule import Rule
    from rich.table import Table
    from rich.text import Text
    from rich.cells import cell_len as _cl
    UI, _RICH = Console(highlight=False), True
except ImportError: UI, _RICH, _cl = None, False, len

try:
    import arabic_reshaper
    from bidi.algorithm import get_display as _bidi_display
    _BIDI = True
except ImportError: _BIDI = False

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.shortcuts import CompleteStyle
    _PT = True
except ImportError: _PT = False


_SLASH_COMMANDS = {
    "/doctor": "check dependencies and environment",
    "/help": "show all commands and usage",
    "/tools": "show available tools per agent",
    "/install": "install missing dependencies",
    "/speak": "toggle reading replies aloud",
    "/tts": "voice engine: install a natural voice, list/choose voices, test",
    "/voice": "voice conversation (--cam, --once, --manual)",
    "/service": "always-on wake-word voice service",
    "/camera": "capture camera frame and analyze it",
    "/see": "alias for /camera",
    "/rules": "constraints, wake words, and platform rules",
    "/ws": "switch workspace folder",
    "/model": "list or switch AI models",
    "/settings": "view or change configuration",
    "/yes": "toggle auto-approve mode",
    "/reset": "drop all task sessions",
    "/rtl": "Persian/Arabic display mode",
    "/clear": "clear terminal screen",
    "/memory": "inspect and manage memory",
    "/skills": "list or inspect saved skills",
    "/skill": "create, edit, or toggle skills",
    "/cog": "toggle think/act/reflect cognition",
    "/connect": "connect external tools (email, Figma, APIs)",
    "/plugins": "manage Alf plugins",
    "/mcp": "manage external MCP tool servers",
    "/vault": "manage stored secrets",
    "/social": "your social accounts: add a login, grants (every action asks you), log",
    "/tasks": "list task sessions; /tasks <id> shows one",
    "/browser": "list browsers or open one: /browser chrome [url]",
    "/code": "project map, or /code <question> to explain the code",
    "/cancel": "cancel running or queued tasks",
    "/queue": "view task queue status",
    "/keys": "show key bindings",
    "/exit": "quit Alf",
}

CFG.setdefault("rtl", "auto")

UIS = {"t0": time.time(), "tools": 0, "session": None}
_TURN = threading.local()      # per request: parallel voice tasks each time and count their own work


def ui_turn_start():
    _TURN.t0, _TURN.tools = time.time(), 0


def _turn():
    if not hasattr(_TURN, "t0"): ui_turn_start()
    return _TURN

_RTL_RE = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")

_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")

_HEAD = re.compile(r"^\s*#{1,6}\s+(.*)$")


def _has_rtl(t): return bool(_RTL_RE.search(str(t)))

def _w(): return UI.size.width if _RICH else shutil.get_terminal_size().columns

def _rtl_mode():
    m = CFG.get("rtl", "auto")
    if m == "shape" and not _BIDI: return "off"
    if m != "auto": return m
    if os.getenv("TERM_PROGRAM") == "iTerm.app":
        ver = tuple(int(x) for x in re.findall(r"\d+", os.getenv("TERM_PROGRAM_VERSION", "0")))
        if ver >= (3, 6): return "native"
    return "shape" if _BIDI else "off"

def _vis(t):
    t = str(t)
    return _bidi_display(arabic_reshaper.reshape(t), base_dir="R") if _rtl_mode() == "shape" and _has_rtl(t) else t

_CTRL = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])|[\x00-\x08\x0b-\x1f\x7f]")


def plain(text):
    """Terminal escape codes in tool output or web pages (colours, cursor moves, OSC links, window titles) are removed before printing."""
    return _CTRL.sub("", str(text))


def _emit(*parts):
    parts = tuple((plain(p), st) for p, st in parts)
    if _RICH: UI.print(Text.assemble(*parts))
    else: print("".join(p for p, _ in parts))

def _rtl_wrap(text, width):
    lines, cur = [], ""
    for w in text.split():
        if cur and _cl(cur) + 1 + _cl(w) > width: lines.append(cur); cur = w
        else: cur = (cur + " " + w) if cur else w
    return lines + [cur] if cur else lines or [""]

def _say(text, style="", indent=2, first=""):
    """print text; Persian/Arabic lines are wrapped, bidi-ordered and right-aligned for terminals without bidi support"""
    mode, width = _rtl_mode(), _w()
    for k, ln in enumerate(str(text).splitlines() or [""]):
        if mode != "off" and _has_rtl(ln):
            body = (first.strip() + " " if first and k == 0 else "") + ln.strip()
            for l2 in _rtl_wrap(body, max(width - indent - 4, 20)):
                if mode == "shape": v = _vis(l2); _emit((" " * max(width - 2 - _cl(v), 0) + v, style))
                else: _emit(("\u200f" + l2, style))
        else: _emit((" " * indent + (first if k == 0 else " " * _cl(first)) + ln, style))


def _markdown(text, bullet="●"):
    mode, buf, fence, state = _rtl_mode(), [], False, {"first": bool(bullet)}
    def flush():
        if any(x.strip() for x in buf):
            md = "\n".join(buf)
            if not _RICH: print("\n".join("  " + x for x in buf))
            elif state["first"]:
                g = Table.grid(padding=(0, 1)); g.add_column(width=1, no_wrap=True); g.add_column(ratio=1); g.add_row(Text(bullet, style="bold white"), Markdown(md)); UI.print(g)
            else: UI.print(Padding(Markdown(md), (0, 0, 0, 2)))
            state["first"] = False
        buf.clear()
    for ln in str(text).splitlines():
        if ln.strip().startswith("```"): fence = not fence; buf.append(ln); continue
        if not fence and mode != "off" and _has_rtl(ln) and not ln.lstrip().startswith("|"):
            flush(); m, h = _BULLET.match(ln), _HEAD.match(ln)
            body = re.sub(r"(\*\*|__|`)", "", m.group(1) if m else h.group(1) if h else ln)
            _say(body, "bold" if h else "", 2, bullet if state["first"] else ("•" if m else "")); state["first"] = False
        else: buf.append(ln)
    flush()


def ui_banner():
    cwd = str(ROOT).replace(str(Path.home()), "~")
    if _RICH:
        UI.print(Panel(Text.assemble(("✻ ", "bold orange3"), ("Local Agent\n", "bold"), (f"  {CFG['model']} · {CFG['base_url']}\n", "grey62"), (f"  cwd: {cwd}", "grey62")), border_style="orange3", expand=False, padding=(0, 2)))
        UI.print(Text(f"  /help for commands · esc then enter = new line · ctrl-c interrupts · RTL mode: {_rtl_mode()} (/rtl)\n", style="grey50"))
    else: print(f"Local Agent | {CFG['model']} | {cwd}\n")

def ui_input(prompt):
    if _PT and sys.stdin.isatty(): return PromptSession().prompt(prompt)
    return input(prompt)


if _PT:
    class SlashCommandCompleter(Completer):
        def __init__(self, commands):
            self.commands = commands

        def get_completions(self, document, complete_event):
            text = document.text_before_cursor
            if text.startswith("/") and " " not in text and "\n" not in text:
                for cmd, desc in self.commands.items():
                    if cmd.startswith(text):
                        yield Completion(cmd, start_position=-len(text), display_meta=desc)

    _SLASH_COMPLETER = SlashCommandCompleter(_SLASH_COMMANDS)
else:
    SlashCommandCompleter = None
    _SLASH_COMPLETER = None


def ui_prompt():
    if _RICH: UI.print(Rule(style="grey35"))
    if _PT and sys.stdin.isatty():
        if UIS["session"] is None:
            kb = KeyBindings()

            @kb.add("escape", "enter")
            def _newline(event):
                event.current_buffer.insert_text("\n")

            @kb.add("tab")
            def _tab(event):
                buf = event.current_buffer
                if buf.complete_state:
                    buf.complete_next()
                elif buf.text.startswith("/"):
                    buf.start_completion(select_first=True)
                else:
                    buf.insert_text("    ")

            UIS["session"] = PromptSession(
                history=FileHistory(str(Path.home() / ".agent_history_pt")),
                key_bindings=kb,
                completer=_SLASH_COMPLETER,
                complete_while_typing=True,
                complete_style=CompleteStyle.COLUMN,
                multiline=False,
            )
        line = UIS["session"].prompt(
            [("bold fg:ansicyan", "❯ ")],
            bottom_toolbar=lambda: f" {ROOT.name} · {CFG['model']} · rtl:{_rtl_mode()} · /help ",
            completer=_SLASH_COMPLETER,
            complete_while_typing=True,
            complete_style=CompleteStyle.MULTI_COLUMN,
            reserve_space_for_menu=8,
        )
    else: line = input("❯ ")
    UIS.update(t0=time.time(), tools=0); ui_turn_start()
    if _rtl_mode() == "shape" and _has_rtl(line): _say(line.strip(), "grey50", 2, "▸ ")
    return line


_HIDE = ("content", "slides", "rows", "layers", "characters", "spec", "summary", "files")

def _argv(v):
    t = str(v).replace("\n", " ")
    return t[:48] + "…" if len(t) > 50 else t

def ui_tool(indent, agent, name, args):
    UIS["tools"] += 1; _turn().tools += 1
    a = ", ".join(f"{k}=…" if k in _HIDE else f'{k}="{_vis(_argv(v))}"' for k, v in args.items())
    who = "" if agent.name == "orchestrator" else agent.name + " › "
    _emit((indent, ""), ("● ", "bold cyan"), (who, "magenta"), (name, "bold"), (f"({a})", "grey62"))

def ui_result(indent, name, result):
    r = str(result).strip(); lines = r.splitlines() or [""]; first = next(iter(lines))
    bad = r.startswith(("ERROR", "MISSING_DEPENDENCY", "FAILED", "BLOCKED", "DECLINED"))
    if name == "finish" and not bad: return
    if bad: shown = [first[:200]]
    elif name == "read_file": shown = [f"Read {len(lines)} lines"]
    elif name == "list_dir": shown = [f"Listed {len(lines)} entries"]
    elif name == "run_command": shown = [x[:120] for x in lines if x.strip() and not x.startswith(("stdout:", "stderr:"))][:4] or ["(no output)"]
    else: shown = [first[:120]]
    more = len(lines) - len(shown) if not bad and name not in ("read_file", "list_dir", "run_command") else 0
    for k, ln in enumerate(shown):
        _emit((indent + "  " + ("⎿  " if k == 0 else "   "), "grey50"), (("✗ " if bad and k == 0 else "") + _vis(ln) + (f"  (+{more} lines)" if more > 0 and k == len(shown) - 1 else ""), "red" if bad else "grey62"))

def ui_sub_start(name, task): _emit(("    ⎿  ", "grey50"), (f"{name} working: ", "magenta"), (_vis(str(task)[:90]).replace("\n", " "), "grey62"))

def ui_sub_done(_name): pass

def ui_warn(t): _emit(("  ⚠ ", "yellow"), (_vis(t), "yellow"))

def ui_error(e): _emit(("✗ ", "bold red"), (_vis(str(e)), "red"))

def ui_thought(indent, _agent, t): _say(t[:220], "italic grey50", len(indent), "✻ ")

def ui_think(plan):
    _emit(("✻ ", "bold orange3"), ("Plan: ", "bold"), (_vis(plan["goal"]), "grey70"))
    for st in plan["steps"]: _say(st, "grey62", 2, "☐ ")
    if plan["risks"]: _say(plan["risks"], "yellow", 2, "⚠ ")

def ui_reflect(r):
    col = {"ok": "green", "retry": "yellow", "blocked": "red"}.get(r["verdict"], "grey62")
    _emit(("  ↺ ", col), (f"Self-check: {r['verdict']}", col), (_vis(" - " + r["reason"]) if r["reason"] else "", "grey62"))

def _answer_rule(label, col):
    """A titled rule above the final answer, so it stands apart from the grey progress, thought and report lines."""
    if _RICH: UI.print(Rule(Text(f" {label} ", style=f"bold {col}"), style=col, align="left"))
    else: print(f"-- {label} --")

def ui_answer(reply):
    r = str(reply).strip(); ok, blocked = r.startswith("✅"), r.startswith("⛔")
    body = r[1:].strip() if ok or blocked else r
    files, m = [], re.search(r"\n?Files: (.*)$", body, re.S)
    if ok and m: files = [f.strip() for f in m.group(1).split(",") if f.strip()]; body = body[:m.start()].strip()
    _emit(("", ""))
    if ok or blocked:
        col = "green" if ok else "red"; _emit(("● ", "bold " + col), ("Done" if ok else "Blocked", "bold " + col)); _markdown(body, bullet="")
    else: _markdown(body)
    if files:
        _emit(("  ⎿  ", "grey50"), (f"Files ({len(files)})", "bold"))
        for f in files: _emit(("       ", ""), (f, "cyan"))
    t = _turn()
    if t.tools: _emit(("\n  ✻ ", "orange3"), (f"Worked for {int(time.time() - t.t0)}s · {t.tools} tool call{'s' if t.tools != 1 else ''}", "grey50"))
    ui_turn_start()
    _emit(("", ""))

def _thinking(fn, _agent, _label="is thinking"):
    return fn()

def ui_ack():
    """Printed the moment a prompt is accepted, before any checks or planning, so the user knows the task was received."""
    _emit(("  ✓ ", "bold green"), ("Got it, working on it…", "grey62"))

