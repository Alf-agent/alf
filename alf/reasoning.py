"""Think -> Act -> Reflect around every request, learning and context compaction."""
import json
import re
import time
import uuid
from .cognition import ui_reflect, ui_think
from .core import CFG, ROOT, client
from .memory import MEM_DIR, WM, _ask_yes, _build_context, _mem_add, _now, redact_secrets, _sem_add, _skill_preview, _skill_save, _skills, _slug, _wm_reset
from .cognition import _thinking
from .runner import loop

# ---- Think / Act / Reflect
def _llm(system, user):
    r = client.chat.completions.create(model=CFG["model"], temperature=0.1,
                                       messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    return re.sub(r"<think>.*?</think>", "", next(iter(r.choices)).message.content or "", flags=re.S).strip()

def _jparse(t):
    m = re.search(r"\{.*\}", t or "", re.S)
    if not m: return None
    for cand in (m.group(0), re.sub(r",\s*([}\]])", r"\1", m.group(0))):
        try:
            v = json.loads(cand)
            if isinstance(v, dict): return v
        except Exception: pass
    return None

def _think(request, ctx):
    o = _jparse(_llm("You plan work for a team of AI agents. Plan ONLY this request: ignore earlier tasks, and use only the skills listed with it "
                     "(never combine other skills). Reply with ONLY one JSON object and no other text."
                     " Write goal, steps and risks in the same language as the request.",
                     f"Request: {request}\n\n{ctx[:2500]}\n\nJSON keys: goal (one sentence), steps (list of at most 5 short imperative steps), risks (one short sentence or empty)."))
    if not o: return None
    st = o.get("steps") if isinstance(o.get("steps"), list) else []
    return {"goal": str(o.get("goal", ""))[:200], "steps": [str(x)[:140] for x in st if x][:5], "risks": str(o.get("risks", ""))[:200]}

def _reflect(request, plan, out):
    d = {"verdict": "ok", "reason": "", "lesson": "", "user_facts": [], "skill": None}
    try:
        o = _jparse(_llm("You are a strict reviewer of an AI agent's work. Reply with ONLY one JSON object and no other text.",
            f"User request: {request}\nPlan: {plan['steps'] if plan else 'none'}\nTools used: {', '.join(WM.get('tools', [])[-25:])}\n"
            f"Files touched: {', '.join(sorted(set(WM.get('files', []))))[:300]}\nErrors seen: {' | '.join(WM.get('errors', [])[-3:])}\nFinal answer: {out[:900]}\n\n"
            "JSON keys: verdict ('ok' if the request is fully satisfied, 'retry' if something fixable is missing, 'blocked' if only the user can unblock it), "
            "reason (one sentence), lesson (one short reusable lesson, or empty), user_facts (list of at most 2 stable facts or preferences the USER explicitly stated, else []), "
            "skill (null, or an object with name, description, triggers, instructions - ONLY when a reusable multi-step procedure was just worked out)."))
        if o:
            v = str(o.get("verdict", "ok")).lower()
            d.update(verdict=v if v in ("ok", "retry", "blocked") else "ok", reason=str(o.get("reason", ""))[:200], lesson=str(o.get("lesson", ""))[:240])
            d["user_facts"] = [str(x) for x in o.get("user_facts", []) if x][:2] if isinstance(o.get("user_facts"), list) else []
            d["skill"] = o.get("skill") if isinstance(o.get("skill"), dict) else None
    except Exception as e: d["reason"] = f"reflection skipped ({type(e).__name__})"
    return d

def _propose_skill(sk):
    try: name, desc, ins, trig = _slug(sk.get("name", "")), str(sk.get("description", "")), str(sk.get("instructions", "")), str(sk.get("triggers", ""))
    except Exception: return
    dec = MEM_DIR / "declined_skills.txt"
    if not name or not desc or len(ins) < 20: return
    if name in _skills(): return
    if dec.exists() and name in dec.read_text(encoding="utf-8").split(): return
    print("\n💡 I worked out a reusable procedure. Proposed new skill:"); _skill_preview(name, desc, trig, ins)
    if _ask_yes("save this skill for future requests?"): print("   " + _skill_save(name, desc, ins, trig, "agent"))
    else:
        MEM_DIR.mkdir(parents=True, exist_ok=True)
        with dec.open("a", encoding="utf-8") as fh: fh.write(name + "\n")

_USER_FACT = re.compile(r"\b(user|i|my|we|our|prefers?|always|never|usually|likes?|dislikes?|wants?|uses?|deploys?|works?)\b", re.I)
_TASK_WORDS = re.compile(r"\b(script|task|request|this|file|files|code|function|requires?)\b", re.I)

_EVENT = re.compile(r"^\s*(the )?user (asked|opened|wants|wanted|needs|needed|requested|said|tried|is asking|was|has asked)\b", re.I)


def _is_user_fact(f, request=""):
    """A lasting fact the user stated about themselves, not a log of what happened in this task."""
    from .memory import _REMEMBER_ASKED  # pylint: disable=import-outside-toplevel
    f = str(f)
    if len(f.split()) < 4 or f.startswith(("/", "~", "http")) or _EVENT.search(f): return False
    if request and not _REMEMBER_ASKED.search(request): return False
    return bool(_USER_FACT.search(f)) and not _TASK_WORDS.search(f)

def _learn(request, plan, out, r):
    _mem_add("episodic", {"id": uuid.uuid4().hex[:6], "ts": _now(), "workspace": str(ROOT), "request": redact_secrets(request[:400]), "plan": plan["steps"] if plan else [],
                          "outcome": redact_secrets(out[:400]), "verdict": r["verdict"], "lesson": r["lesson"], "tools": sorted(set(WM.get("tools", [])))[:30],
                          "files": sorted(set(WM.get("files", [])))[:20], "errors": [redact_secrets(e) for e in WM.get("errors", [])[-3:]], "secs": round(time.time() - WM.get("t0", time.time()), 1)}, 500)
    for f in r["user_facts"]:
        if r["verdict"] == "ok" and _is_user_fact(f, request): print("💾 " + _sem_add(f, "user,auto", "auto"))
    if r["skill"] and CFG.get("auto_skill", True) and r["verdict"] == "ok" and len(set(WM.get("tools", []))) >= 3: _propose_skill(r["skill"])


def _text_of(content):
    if isinstance(content, list):
        return " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text")
    return str(content or "")


def compact_history(msgs):
    if sum(len(_text_of(m.get("content"))) for m in msgs) <= CFG["ctx_chars"]: return
    users = [i for i, m in enumerate(msgs) if m.get("role") == "user"]
    if len(users) < 4: return
    cut, start = users[len(users) - 2], (1 if msgs and next(iter(msgs)).get("role") == "system" else 0)
    lines = []
    for m in msgs[start:cut]:
        c = _text_of(m.get("content")).strip()
        if m.get("role") == "user": lines.append("USER: " + c[:600])
        elif m.get("role") == "assistant" and c: lines.append("AGENT: " + c[:500])
        elif m.get("role") == "tool": lines.append("TOOL: " + c[:120])
    try: summ = _llm("You compress conversations. Keep decisions, file paths, names, user preferences and open problems. At most 250 words.", "\n".join(lines)[:12000])
    except Exception: return
    msgs[start:cut] = [{"role": "user", "content": "[Summary of the earlier conversation]\n" + summ}]
    print("🗜  context compacted")


def think_act_reflect(agent, msgs, request):
    if not CFG.get("cognition", True) or not msgs or msgs[len(msgs) - 1].get("role") != "user": return loop(agent, msgs)
    compact_history(msgs)
    idx = len(msgs) - 1; original = msgs[idx]["content"]
    _wm_reset(request)
    try:
        def _plan():
            c = _build_context(request, agent.name)
            return c, (_think(request, c) if len(request.split()) >= 4 else None)
        ctx, plan = _thinking(_plan, agent, "is planning")
    except Exception as e:
        ctx, plan = "", None; print(f"⚠ think skipped: {type(e).__name__}: {e}")
    extra = ("\n\n[MEMORY CONTEXT - use it when relevant]\n" + ctx) if ctx else ""
    if plan and plan["steps"]:
        WM["plan"] = plan["steps"]; ui_think(plan)
        extra += "\n\n[PLAN - follow it, adapt if reality differs]\n" + "\n".join(f"{i}. {st}" for i, st in enumerate(plan["steps"], 1))
    if isinstance(original, list):
        msgs[idx]["content"] = [*original, {"type": "text", "text": extra}] if extra else original
    else:
        msgs[idx]["content"] = original + extra
    try:
        out = loop(agent, msgs)
        r = _reflect(request, plan, out)
        ui_reflect(r)
        if r["verdict"] == "retry" and not out.startswith(("✅", "⛔")):
            msgs.append({"role": "user", "content": f"Self-check: the request is not fully satisfied yet ({r['reason']}). Recent errors: {' | '.join(WM.get('errors', [])[-2:]) or 'none'}. Fix it now with your tools, then reply or call finish."})
            out = loop(agent, msgs); r["verdict"] = "retried"
        _learn(request, plan, out, r)
    finally: msgs[idx]["content"] = original
    return out
