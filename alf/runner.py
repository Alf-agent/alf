"""The tool-calling loop, delegation and finish."""
import inspect
import json
import re
from . import core, rules
from .agents import AGENTS
from .cognition import _thinking, ui_result, ui_sub_done, ui_sub_start, ui_tool, ui_warn
from .core import CFG, REG, as_list, client, safe, schema, tool
from .deps import MissingDependency, PENDING, announce_missing, install_hint
from .memory import WM, _agent_context, _show_thought, _wm_note

_WHOLE_PAGE = re.compile(r"landing page|website|web ?page|single-?page|dashboard|portfolio|\bhero\b|navigation bar|features grid|self-contained|html\W{0,3}css|interactive", re.I)
_MIN_CHARS = {".html": 4000, ".htm": 4000, ".css": 1200, ".js": 1200}   # only enforced when the task asks for a whole page or site
EXPECT_BIG = core.ThreadLocalSet()   # per task thread

_WRITERS = {"write_file": "path", "copy_path": "dst", "move_path": "dst", "download_file": "dest", "extract_archive": "dest",
            "create_document": "path", "github_download_file": "dest", "github_release_download": "dest_dir", "make_video": "path"}


def _dest_of(name, args):
    """Where a writing tool puts its result (write_ok limits every writer, not only write_file)."""
    key = _WRITERS.get(name)
    return str(args.get(key, "")) if key else None


def _stub(p):
    """Size of a deliverable that a whole-page task asked for but that is still a stub, else 0."""
    lo = _MIN_CHARS.get(p.suffix.lower())
    if not lo or str(p) not in EXPECT_BIG or not p.is_file(): return 0
    n = len(p.read_text(errors="ignore"))
    return n if n < lo else 0

def missing_files(files):
    bad = []
    for f in files:
        try: p = safe(f); state = "ok" if (p.is_file() and p.stat().st_size > 0) or p.is_dir() else ("empty" if p.is_file() else "missing")
        except Exception: state = "missing"
        if state == "empty": bad.append(f + " (exists but is EMPTY: write real content into it)")
        elif state == "missing": bad.append(f)
        elif _stub(p): bad.append(f"{f} (only {_stub(p)} characters: this is a stub. Rewrite it COMPLETE, with every section, style and script the task asked for)")
    return bad


def last_errors(msgs, n=3):
    errs = [m["content"][:220] for m in msgs if m.get("role") == "tool" and str(m.get("content", "")).startswith(("ERROR", "MISSING_DEPENDENCY"))]
    return " | ".join(errs[-n:]) or "none recorded"


@tool("Give a task to a sub-agent: coder, tester, reviewer, researcher, writer, designer, downloader or architect. "
      "ALWAYS list expected_files: they are verified when the sub-agent finishes, and the sub-agent is re-run once if any is missing.",
      agent=("string", "coder | tester | reviewer | researcher | writer | designer | downloader | architect"),
      task=("string", "Complete task with context and exact file paths"),
      expected_files=("array", "Files that must exist and be non-empty when the task is done", False))
def delegate(agent, task, expected_files=None):
    a = AGENTS.get(agent)
    if not a: return f"unknown agent '{agent}'. use: {', '.join(AGENTS)}"
    files = as_list(expected_files) if expected_files else []
    if _WHOLE_PAGE.search(task + " " + str(WM.get("goal", ""))):
        for f in files:
            try: EXPECT_BIG.add(str(safe(f)))
            except Exception: pass
    ui_sub_start(a.name, task)
    msgs = [{"role": "system", "content": a.system}, {"role": "user", "content": task + _agent_context(task, a.name)}]
    out = loop(a, msgs, indent="    ")
    for attempt in range(2):
        if any(str(m.get("content", "")).startswith("MISSING_DEPENDENCY") for m in msgs if m.get("role") == "tool"):
            return f"MISSING_DEPENDENCY reported by {a.name}. {last_errors(msgs)}"
        missing = missing_files(files)
        if not missing: break
        if attempt == 1:
            ui_warn(f"{a.name} failed: missing {missing}")
            return f"FAILED: {a.name} did not create: {', '.join(missing)}. Last errors: {last_errors(msgs)}. Agent said: {out[:400]}"
        ui_warn(f"verification failed, re-running {a.name}: missing {missing}")
        msgs.append({"role": "user", "content": f"Verification failed: these deliverables are missing or empty: {', '.join(missing)}. "
                     f"Last errors: {last_errors(msgs)}. Create them now with your tools; do not just describe them."})
        out = loop(a, msgs, indent="    ")
    ui_sub_done(a.name)
    return (f"OK: verified {', '.join(files)}\n" if files else "") + out

@tool("Finish the task. Call it only after the deliverables exist. status 'done' checks that every listed file exists and is non-empty; "
      "status 'blocked' reports the exact blocker and what the user must do.",
      status=("string", "done | blocked"), summary=("string", "What was done, or the exact blocker"), files=("array", "Deliverable file paths", False))
def finish(status, summary, files=None):
    fl = as_list(files) if files else []
    if status == "blocked": return "BLOCKED: " + summary
    miss = missing_files(fl)
    if miss: return "ERROR: not done, these deliverables are missing or empty: " + ", ".join(miss) + ". Delegate again to create them, or finish with status 'blocked'."
    return "DONE: " + summary + ("\nFiles: " + ", ".join(fl) if fl else "")


def short(args):
    return ", ".join(f"{k}=…" if k in ("content", "slides", "rows") else f"{k}={str(v)[:60]!r}" for k, v in args.items())


def _repeats(messages):
    n = 0
    for m in reversed(messages):
        if m.get("role") == "user": break
        if m.get("role") == "tool" and str(m.get("content", "")).startswith("ERROR: this identical call already failed"): n += 1
    return n


def _execute_tool(agent, call, messages, failed, indent):
    name, args, blocked = call.function.name, {}, None
    try:
        args = json.loads(call.function.arguments or "{}")
        ui_tool(indent, agent, name, args)
        if name not in agent.tools:
            result = f"ERROR: tool {name} not allowed for {agent.name}"
        elif agent.write_ok and _dest_of(name, args) is not None and not agent.write_ok(_dest_of(name, args)):
            result = f"ERROR: {agent.name} may only write to: {agent.write_hint or 'its allowed paths'} (got '{_dest_of(name, args)}'). Use an allowed path."
        elif (name, json.dumps(args, sort_keys=True)) in failed:
            result = "ERROR: this identical call already failed; do not repeat it. Change the arguments or stop and report the problem."
            if _repeats(messages) >= 2:
                blocked = "BLOCKED: stopped because the same failing call (" + name + ") was repeated. Last errors: " + last_errors(messages)
        else:
            allowed, reason = rules.check_tool_permission(agent.name, name, args)
            if not allowed:
                result = f"ERROR: permission denied: {reason}"
            else:
                fn = REG[name]["fn"]
                params = inspect.signature(fn).parameters
                if not any(x.kind == x.VAR_KEYWORD for x in params.values()):
                    extra = sorted(set(args) - set(params))
                    if extra:                        # small models invent arguments (browser_compose_email(url=...)): drop them
                        args = {k: v for k, v in args.items() if k in params}
                        ui_warn(f"{name}: ignored unknown argument(s) {', '.join(extra)}")
                result = fn(**args)
    except MissingDependency as error:
        PENDING.add(error.key); announce_missing(error.key)
        result = (f"MISSING_DEPENDENCY: '{error.key}' is not installed. Not retryable. Stop using this tool. "
                  f"Report to your caller that the user must install it with: {install_hint(error.key)}")
    except Exception as error:
        result = f"ERROR: {type(error).__name__}: {error}"
    if str(result).startswith(("ERROR", "MISSING_DEPENDENCY")):
        failed.add((name, json.dumps(args, sort_keys=True)))
    ui_result(indent, name, result)
    messages.append({"role": "tool", "tool_call_id": call.id, "content": str(result)[:6000]})
    _wm_note(agent.name, name, args, result)
    return name, result, blocked


_BOILERPLATE_FINISH = re.compile(
    r"^(?:(?:verified\s+)?no\s+(?:pending\s+)?deliverables\b|before replying,\s*verify|the request (?:is satisfied|was answered)\b)",
    re.I,
)
_DELIVERABLE_TOOLS = {"delegate", "write_file", "create_document", "create_spreadsheet", "create_presentation", "create_chart"}


def _finished_output(done, user_facing, said, last_answer=""):
    out = done.replace("DONE: ", "✅ ", 1).replace("BLOCKED: ", "⛔ ", 1)
    if user_facing and out.startswith("✅"):
        match = re.search(r"\nFiles: .*$", out, re.S)
        out = "✅ " + said + (match.group(0) if match else "")
    elif out.startswith("✅") and last_answer:
        body = re.sub(r"\nFiles: .*$", "", out[2:].strip(), flags=re.S).strip()
        if not body or _BOILERPLATE_FINISH.search(body):
            match = re.search(r"\nFiles: .*$", out, re.S)
            out = "✅ " + last_answer + (match.group(0) if match else "")
    return out


def loop(agent, messages, indent=""):
    tools = [schema(t) for t in agent.tools]
    failed, nudges, done, last_answer, used_deliverable_tool = set(), 0, None, "", False
    for _ in range(CFG["max_steps"]):
        msg = _thinking(lambda: next(iter(client.chat.completions.create(model=CFG["model"], messages=messages, tools=tools, temperature=0.1).choices)).message, agent)
        messages.append(msg.model_dump(exclude_none=True))
        said = re.sub(r"<think>.*?</think>", "", msg.content or "", flags=re.S).strip()
        user_facing = agent.name == "orchestrator" and len(said) >= 20 and any(c.function.name == "finish" for c in msg.tool_calls or [])
        if not user_facing: _show_thought(msg, agent, indent)       # text written next to finish() is the answer itself, not a thought
        if not msg.tool_calls:
            text = re.sub(r"<think>.*?</think>", "", msg.content or "", flags=re.S).strip()
            if len(text) >= 15: last_answer = text
            if agent.must_finish and nudges < 2 and (used_deliverable_tool or len(text) < 15):
                nudges += 1
                messages.append({"role": "user", "content": "Before replying, verify the deliverables and call finish(status, summary, files). "
                                 "If the request was only a question or is already satisfied, call finish with status 'done' and your answer as the summary. "
                                 "If you are truly blocked, use status 'blocked' with the exact action the user must take."})
                continue
            return text
        for call in msg.tool_calls:
            name, result, blocked = _execute_tool(agent, call, messages, failed, indent)
            if name in _DELIVERABLE_TOOLS: used_deliverable_tool = True
            if blocked: done = blocked
            if name == "finish" and str(result).startswith(("DONE", "BLOCKED")): done = str(result)
        if done:
            return _finished_output(done, user_facing, said, last_answer)
    return "stopped: max steps reached"
