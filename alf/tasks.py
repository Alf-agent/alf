"""Task sessions: every request runs in its own session (conversation, working memory, skills), so tasks never mix.

A follow-up that the user explicitly ties to an earlier task resumes THAT task's session; everything else starts clean.
"""
import json
import re
import itertools
import threading
import time
from contextlib import contextmanager
from .agents import ORCH
from .core import CFG

CFG.setdefault("isolate_tasks", True)    # False = one shared conversation for every request (the old behaviour)
CFG.setdefault("max_sessions", 20)       # how many finished task sessions are kept for follow-ups

_ids = itertools.count(1)
_LOCK = threading.RLock()
_LOCAL = threading.local()
SESSIONS = {}          # id -> TaskSession, oldest first
SHARED_ID = 0          # the session used when isolate_tasks is off


class TaskSession:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """One task: its own message history, the skills chosen for it and its outcome."""
    def __init__(self, request, sid=None):
        self.id = sid if sid is not None else next(_ids)
        self.request = " ".join(str(request).split())[:300]
        self.messages = [{"role": "system", "content": ORCH.system}]
        self.skills = None        # skill names locked for this task; None = not chosen yet
        self.outcome, self.summary, self.turns = "new", "", 0
        self.created = self.updated = time.time()

    def brief(self):
        sk = ", ".join(self.skills) if self.skills else "-"
        return f"#{self.id} [{self.outcome}] turns:{self.turns} skills:{sk} | {self.request[:70]}"


def new(request, sid=None):
    with _LOCK:
        if sid is not None and sid in SESSIONS: sid = None          # never overwrite a live session
        s = TaskSession(request, sid)
        SESSIONS[s.id] = s
        keep = max(int(CFG.get("max_sessions", 20) or 20), 1)
        for old in list(SESSIONS)[:-keep]:
            if old not in (s.id, SHARED_ID): SESSIONS.pop(old, None)      # the shared conversation is never evicted
        return s


def get(sid):
    try: return SESSIONS.get(int(sid))
    except (TypeError, ValueError): return None


def clear():
    with _LOCK: SESSIONS.clear()


def current():
    """The task session running on this thread (sub-agents run on the same thread), or None."""
    return getattr(_LOCAL, "session", None)


@contextmanager
def activate(sess):
    prev = current(); _LOCAL.session = sess
    try: yield sess
    finally: _LOCAL.session = prev


def repair(messages):
    """After a cancel in the middle of a step, give every unanswered tool call a result so the conversation stays valid."""
    for i in range(len(messages) - 1, 0, -1):
        m = messages[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            answered = {x.get("tool_call_id") for x in messages[i + 1:] if x.get("role") == "tool"}
            for c in m["tool_calls"]:
                if c["id"] not in answered: messages.append({"role": "tool", "tool_call_id": c["id"], "content": "cancelled by the user"})
            return


def _session_for(request, session, sid):
    if session is not None: return session
    if not CFG.get("isolate_tasks", True):
        return SESSIONS.get(SHARED_ID) or new("shared conversation", SHARED_ID)
    return new(request, sid)


_REFERS_BACK = re.compile(
    r"\b(before|earlier|previous(ly)?|last (time|one|request|task)|again|already|still|you (just )?(opened|made|created|wrote|started|did|found|said|sent)|"
    r"(that|the same|this) (email|mail|page|tab|site|file|folder|window|browser|app|one|account|document|project)|where were we|continue|resume|"
    r"what (were|are) you doing|are you (done|finished)|did you)\b"
    r"|قبل|قبلا|پیش|دوباره|همون|همان|که باز کردی|که ساختی|ادامه بده|چی شد|تموم شد", re.I)


def _actions(sess, limit=4):
    """What a task actually did, in short: the tools it called with their main arguments."""
    acts = list(getattr(sess, "actions", []))
    for m in sess.messages:
        for c in m.get("tool_calls") or []:
            try:
                fn = c["function"]; args = json.loads(fn.get("arguments") or "{}")
                brief = ", ".join(f"{k}={str(v)[:50]}" for k, v in list(args.items())[:3] if v not in ("", None))
                acts.append(f"{fn['name']}({brief})")
            except Exception: continue
    return acts[-limit:]


def recent_note(request, current_id=None):
    """When a request refers to earlier work ('the email you opened before'), give it a short, read-only record of the
    recent requests: what was asked, what Alf did, and how it ended. Unrelated requests stay fully isolated."""
    if not _REFERS_BACK.search(str(request or "")): return ""
    with _LOCK: recent = [x for x in SESSIONS.values() if x.id not in (current_id, SHARED_ID)][-5:]
    if not recent: return ""
    lines = []
    for x in recent:
        did = "; ".join(_actions(x))
        lines.append(f"- #{x.id} [{x.outcome}] {x.request[:120]}" + (f" | did: {did}" if did else "") + (f" | result: {x.summary[:140]}" if x.summary else ""))
    return ("\n\n[RECENT REQUESTS - the user refers to earlier work; use this record to know what they mean. Do not redo finished work "
            "unless asked. Still-running ones are marked [running].]\n" + "\n".join(lines))


def run(content, request, session=None, sid=None):
    """Run one request in its own fresh session, or in `session` when it is an explicit follow-up. Returns the reply."""
    from . import browser, lang, reasoning, runner  # pylint: disable=import-outside-toplevel   (reasoning imports the agent loop, which imports memory -> tasks)
    quick = browser.try_quick(request) if session is None else None    # 'open chrome', 'open firefox and go to x': no model call needed
    if quick is None and session is None:
        from . import system  # pylint: disable=import-outside-toplevel
        quick = system.try_quick(request)                                # 'open Spotify', 'volume up', 'lock the screen' 
    if quick is not None:
        if lang.target(request) == "fa": quick = lang.quick_fa(quick) or lang.finalize(quick, request)   # "کروم رو باز کن" -> Persian reply
        sess = new(request, sid); sess.turns, sess.outcome, sess.summary = 1, "finished", quick
        sess.actions = [quick[:120]]
        return quick
    sess = _session_for(request, session, sid)
    lang_note = lang.note(request)              # first: it records "speak Persian" before the system rule is built
    sess.messages[0]["content"] = ORCH.system + lang.system_note(request)
    sess.messages.append({"role": "user", "content": content + lang_note + recent_note(request, sess.id)})
    sess.turns += 1; sess.outcome = "running"
    from .cognition import ui_turn_start  # pylint: disable=import-outside-toplevel
    ui_turn_start()
    runner.EXPECT_BIG.clear()                    # whole-page size checks belong to one task only
    with activate(sess):
        try:
            out = reasoning.think_act_reflect(ORCH, sess.messages, request)
            sess.outcome = "finished"
        except KeyboardInterrupt:
            sess.outcome = "cancelled"; repair(sess.messages); raise
        except Exception:
            sess.outcome = "error"; raise
        finally:
            sess.updated = time.time()
    out = lang.finalize(out, request)            # answer in the user's language, even when a small model drifted to English
    sess.summary = " ".join(str(out).split())[:200]
    return out


def tasks_command(arg=""):
    """/tasks            list task sessions
       /tasks <id>       show one session (request, skills, conversation outline)"""
    arg = (arg or "").strip()
    if not arg:
        if not SESSIONS: print("no task sessions yet"); return True
        print(f"task sessions (isolated: {'on' if CFG.get('isolate_tasks', True) else 'off'}):")
        for s in SESSIONS.values(): print("  " + s.brief())
        print("/tasks <id> shows one; a follow-up like 'did you fix it?' asks which task it belongs to and continues that session only")
        return True
    s = get(arg.lstrip("#"))
    if not s: print("no task session with that id"); return True
    print(s.brief())
    if s.summary: print("  result: " + s.summary)
    for m in s.messages[1:]:
        role, c = m.get("role"), m.get("content")
        text = c if isinstance(c, str) else " ".join(str(p.get("text", "")) for p in c or [] if isinstance(p, dict))
        calls = ", ".join(t["function"]["name"] for t in m.get("tool_calls") or [] if isinstance(t, dict) and "function" in t)
        line = (text or "").replace("\n", " ").strip()[:110]
        if role == "user": print(f"  USER: {line}")
        elif role == "assistant": print(f"  ALF:  {line}" + (f"  -> {calls}" if calls else ""))
    return True
