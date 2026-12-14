"""The tool-calling loop, delegation and finish."""
import json
import re
from .agents import AGENTS
from .cognition import _thinking, ui_result, ui_sub_done, ui_sub_start, ui_tool, ui_warn
from .core import CFG, REG, as_list, client, safe, schema, tool
from .deps import MissingDependency, PENDING, announce_missing, install_hint
from .memory import _agent_context, _show_thought, _wm_note

def missing_files(files):
    bad = []
    for f in files:
        try: p = safe(f); state = "ok" if (p.is_file() and p.stat().st_size > 0) or p.is_dir() else ("empty" if p.is_file() else "missing")
        except Exception: state = "missing"
        if state == "empty": bad.append(f + " (exists but is EMPTY: write real content into it)")
        elif state == "missing": bad.append(f)
    return bad


def last_errors(msgs, n=3):
    errs = [m["content"][:220] for m in msgs if m.get("role") == "tool" and str(m.get("content", "")).startswith(("ERROR", "MISSING_DEPENDENCY"))]
    return " | ".join(errs[-n:]) or "none recorded"


@tool("Give a task to a sub-agent: coder, tester, reviewer, researcher, writer, designer or downloader. "
      "ALWAYS list expected_files: they are verified when the sub-agent finishes, and the sub-agent is re-run once if any is missing.",
      agent=("string", "coder | tester | reviewer | researcher | writer | designer | downloader"),
      task=("string", "Complete task with context and exact file paths"),
      expected_files=("array", "Files that must exist and be non-empty when the task is done", False))
def delegate(agent, task, expected_files=None):
    a = AGENTS.get(agent)
    if not a: return f"unknown agent '{agent}'. use: {', '.join(AGENTS)}"
    files = as_list(expected_files) if expected_files else []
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

def loop(agent, messages, indent=""):
    tools = [schema(t) for t in agent.tools]
    failed, nudges, done = set(), 0, None
    for _ in range(CFG["max_steps"]):
        msg = _thinking(lambda: next(iter(client.chat.completions.create(model=CFG["model"], messages=messages, tools=tools, temperature=0.1).choices)).message, agent)
        messages.append(msg.model_dump(exclude_none=True)); _show_thought(msg, agent, indent)
        if not msg.tool_calls:
            text = re.sub(r"<think>.*?</think>", "", msg.content or "", flags=re.S).strip()
            if agent.must_finish and nudges < 2:
                nudges += 1
                messages.append({"role": "user", "content": "Before replying, verify the deliverables and call finish(status, summary, files). "
                                 "If the request was only a question or is already satisfied, call finish with status 'done' and your answer as the summary. "
                                 "If you are truly blocked, use status 'blocked' with the exact action the user must take."})
                continue
            return text
        for c in msg.tool_calls:
            name, args = c.function.name, {}
            try:
                args = json.loads(c.function.arguments or "{}")
                ui_tool(indent, agent, name, args)
                if name not in agent.tools: result = f"ERROR: tool {name} not allowed for {agent.name}"
                elif name == "write_file" and agent.write_ok and not agent.write_ok(args.get("path", "")):
                    result = f"ERROR: {agent.name} may only write to: {agent.write_hint or 'its allowed paths'} (got '{args.get('path', '')}'). Use an allowed path."
                elif (name, json.dumps(args, sort_keys=True)) in failed:
                    result = "ERROR: this identical call already failed; do not repeat it. Change the arguments or stop and report the problem."
                    if _repeats(messages) >= 2: done = "BLOCKED: stopped because the same failing call (" + name + ") was repeated. Last errors: " + last_errors(messages)
                else: result = REG[name]["fn"](**args)
            except MissingDependency as e:
                PENDING.add(e.key); announce_missing(e.key)
                result = (f"MISSING_DEPENDENCY: '{e.key}' is not installed. Not retryable. Stop using this tool. "
                          f"Report to your caller that the user must install it with: {install_hint(e.key)}")
            except Exception as e:
                result = f"ERROR: {type(e).__name__}: {e}"
            if str(result).startswith(("ERROR", "MISSING_DEPENDENCY")): failed.add((name, json.dumps(args, sort_keys=True)))
            ui_result(indent, name, result)
            messages.append({"role": "tool", "tool_call_id": c.id, "content": str(result)[:6000]}); _wm_note(agent.name, name, args, result)
            if name == "finish" and str(result).startswith(("DONE", "BLOCKED")): done = str(result)
        if done: return done.replace("DONE: ", "✅ ", 1).replace("BLOCKED: ", "⛔ ", 1)
    return "stopped: max steps reached"
