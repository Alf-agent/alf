"""Working, episodic, semantic and procedural memory (skills)."""
import datetime
import json
import os
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from .cognition import ui_thought
from . import core
from .core import CFG, ROOT, tool

MEM_DIR = Path(os.getenv("AGENT_MEMORY_DIR", str(Path.home() / ".agent_memory"))).expanduser()

CFG.setdefault("cognition", True); CFG.setdefault("ctx_chars", 24000); CFG.setdefault("auto_skill", True)

WM = core.ThreadLocalDict()   # working memory of the request being processed — per thread, so parallel tasks never share it


_STOP = set("the a an and or to of in on for with is are was be it this that you your my me we please not can could should would into from "
            "من را رو به از در که این آن با برای یا هم است شد کن کنی کنید بده بکن".split())

def _now(): return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

def _words(t): return {w for w in re.findall(r"\w{3,}", str(t).lower()) if w not in _STOP}

def _rank(items, q, key, n, minscore=1):
    qw, sc = _words(q), []
    for x in reversed(list(items)):
        k = len(qw & _words(key(x)))
        if k >= minscore: sc.append((k, x))
    sc.sort(key=lambda t: t[:1], reverse=True)
    return [x for _, x in sc[:n]]


def _mem_file(kind):
    MEM_DIR.mkdir(parents=True, exist_ok=True); return MEM_DIR / f"{kind}.jsonl"

_MEM_LOCK = threading.RLock()     # parallel tasks write memory files too: read-modify-write must not interleave


def _mem_read(kind):
    f, out, bad = _mem_file(kind), [], 0
    with _MEM_LOCK:
        if f.exists():
            for ln in f.read_text(encoding="utf-8").splitlines():
                try: out.append(json.loads(ln))
                except Exception: bad += 1
    if bad: print(f"⚠ {f.name}: {bad} unreadable line(s) skipped")
    return out

def _mem_write(kind, items):
    with _MEM_LOCK:
        core.write_private(_mem_file(kind), "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items))   # atomic: a crash never truncates it

def _mem_add(kind, item, cap=500):
    with _MEM_LOCK: _mem_write(kind, (_mem_read(kind) + [item])[-cap:])


def redact_secrets(text):
    """Episodes keep what was asked and what happened, never keys or passwords that were in it."""
    t = str(text or "")
    t = re.sub(r"\b(sk|pk|rk|ghp|gho|ghs|github_pat|xox[abpr]|AKIA|AIza|ya29)[-_A-Za-z0-9]{8,}", "[REDACTED]", t)
    t = re.sub(r"(?i)\b(api[_ -]?key|password|passwd|secret|token|bearer)\b(\s*(?:is|=|:)?\s*)\S+", r"\1\2[REDACTED]", t)
    try:
        from . import vault  # pylint: disable=import-outside-toplevel
        t = vault.redact(t)
    except Exception: pass
    return t

def _ask_yes(msg):
    if not sys.stdin.isatty(): return False
    return input(f"      {msg} [y/N] ").strip().lower() == "y"


_SECRET = re.compile(r"(api[_ -]?key|password|passwd|secret|token|private key|sk-[A-Za-z0-9]{10,})", re.I)

def _sem_add(fact, tags="", source="user"):
    fact = " ".join(str(fact).split())[:400]
    if len(fact) < 4: return "ERROR: fact too short"
    if _SECRET.search(fact): return "ERROR: refusing to store something that looks like a secret"
    items = _mem_read("semantic")
    for x in items:
        if x.get("text", "").lower() == fact.lower(): return f"already known (id {x.get('id')})"
    it = {"id": uuid.uuid4().hex[:6], "text": fact, "tags": str(tags), "source": source, "ts": _now()}
    _mem_write("semantic", (items + [it])[-1000:])
    return f"remembered (id {it['id']}): {fact}"


# ---- procedural memory = skills (SKILL.md playbooks)
BUILTIN_SKILLS = Path(__file__).parent / "skills"     # shipped with Alf (reviewed with its code)

def _skill_dirs(): return [BUILTIN_SKILLS, ROOT / ".agent" / "skills", MEM_DIR / "skills"]     # your own skills last, so they win a name clash

def _skill_digest(path):
    import hashlib  # pylint: disable=import-outside-toplevel
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _trusted():
    try: return json.loads((MEM_DIR / "trusted_skills.json").read_text(encoding="utf-8"))
    except Exception: return {}


def trust_skill(path):
    """Remember that the user reviewed this exact workspace skill (path + content hash). Any later change needs a new review."""
    t = _trusted(); t[str(path.resolve())] = _skill_digest(path)
    core.write_private(MEM_DIR / "trusted_skills.json", json.dumps(t, indent=2))


def is_workspace_skill(path):
    parents = Path(path).resolve().parents
    return all(d.resolve() not in parents for d in (Path(MEM_DIR) / "skills", BUILTIN_SKILLS))   # only your own and Alf's built-in skills are trusted

def _slug(n): return re.sub(r"[^a-z0-9_-]+", "-", str(n).lower()).strip("-")[:48]

def _skill_parse(path):
    txt, meta, body = path.read_text(encoding="utf-8"), {}, ""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", txt, re.S)
    if m:
        for ln in m.group(1).splitlines():
            if ":" in ln:
                k, _, v = ln.partition(":"); meta[k.strip().lower()] = v.strip()
        body = m.group(2)
    else: body = txt
    return {"name": meta.get("name") or path.parent.name, "description": meta.get("description", ""), "triggers": meta.get("triggers", ""),
            "by": meta.get("created_by", "user"), "body": body.strip(), "path": path, "enabled": meta.get("enabled", "true").lower() != "false"}

def _skills():
    out = {}
    for d in _skill_dirs():
        if d.is_dir():
            for f in sorted(d.glob("*/SKILL.md")):
                try:
                    sk = _skill_parse(f)
                    if is_workspace_skill(f) and _trusted().get(str(f.resolve())) != _skill_digest(f):
                        sk["enabled"], sk["untrusted"] = False, True   # a project's (maybe cloned) skill is off until you review it
                    out[sk["name"]] = sk
                except Exception: pass
    return out

def _skill_save(name, description, instructions, triggers="", by="user"):
    slug, one = _slug(name), (lambda v: " ".join(str(v).split()))
    if not slug: return "ERROR: bad skill name"
    if not one(description): return "ERROR: a skill needs a one-line description"
    if not (20 <= len(str(instructions).strip()) <= 6000): return "ERROR: instructions must be 20-6000 characters"
    f = MEM_DIR / "skills" / slug / "SKILL.md"; f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"---\nname: {slug}\ndescription: {one(description)}\ntriggers: {one(triggers)}\ncreated_by: {by}\ncreated: {_now()}\n---\n{str(instructions).strip()}\n", encoding="utf-8")
    return f"saved skill '{slug}' -> {f}"

def _skill_preview(slug, description, triggers, instructions):
    print(f"      skill: {slug}\n      when: {description}\n      triggers: {triggers or '-'}")
    for ln in str(instructions).strip().splitlines(): print("      | " + ln)          # the whole body: approve only what you have seen


# Memory is only touched when the user means it: a model must not save its own guesses about a task ("User needs to check
# their account settings...") and then read them back into unrelated later tasks.
_REMEMBER_ASKED = re.compile(r"\b(remember|memori[sz]e|don'?t forget|note (that|down)|keep in mind|save (this|that)|my (name|email|birthday|address|"
                             r"phone|job|wife|husband|son|daughter|favou?rite)\b|i (prefer|like|love|hate|always|never|use|work)\b|call me)"
                             r"|یادت (باشه|بمونه)|به خاطر بسپار|فراموش نکن|یادداشت کن|اسم من|ایمیل من .* است|من .*(دوست دارم|ترجیح می)", re.I)
_RECALL_ASKED = re.compile(r"\b(remember|recall|last time|earlier|before|previous(ly)?|again|as usual|like (last|before)|we (talked|discussed|did)|"
                           r"you (said|told|did)|my (usual|preference|name|email)|what do you know about me)\b"
                           r"|یادته|یادت هست|قبلا|دفعه (قبل|پیش)|مثل همیشه|گفته بودی|گفته بودم", re.I)


def _user_request():
    sess = _task_session()
    return str(getattr(sess, "request", "") or "") if sess is not None else ""


@tool("Save a fact the USER explicitly asked you to remember (or stated about themselves: name, preferences). Never save your own "
      "conclusions about a task, guesses, or secrets.",
      fact=("string", "One short, self-contained sentence"), tags=("string", "comma separated tags, e.g. user,project:blog", "opt"))
def remember(fact, tags=""):
    req = _user_request()
    if req and not _REMEMBER_ASKED.search(req):
        return "not saved: only save what the user asked you to remember or stated about themselves. Just answer the request."
    return _sem_add(fact, tags, "agent")


@tool("Search long-term memory: semantic facts, past requests (episodic) and saved skills. Use it when the request refers to earlier work, preferences or conventions.",
      query=("string", "What to look for"), kind=("string", "all | semantic | episodic | skills", "opt"))
def recall(query, kind="all"):
    req = _user_request()
    if req and kind in ("all", "semantic", "episodic") and not _RECALL_ASKED.search(req):
        return "not searched: this request does not refer to earlier conversations. Answer it on its own, as a new request."
    out = []
    if kind in ("all", "semantic"):
        out += [f"[fact {x['id']}] {x['text']}" for x in _rank(_mem_read("semantic"), query, lambda x: x["text"] + " " + x.get("tags", ""), 6)]
    if kind in ("all", "episodic"):
        out += [f"[episode {x['id']}] {x['ts']}: {x['request'][:120]} -> {x.get('verdict', '?')}. {x.get('lesson', '')}"
                for x in _rank(_mem_read("episodic"), query, lambda x: x.get("request", "") + " " + x.get("lesson", ""), 4)]
    if kind in ("all", "skills"):
        out += [f"[skill {v['name']}] {v['description']}" for v in _rank(list(_skills().values()), query, lambda v: v["name"] + " " + v["description"] + " " + v["triggers"], 4)]
    return "\n".join(out) or "nothing relevant found in memory"


@tool("Delete one memory entry (semantic fact or episode) by its id.", id=("string", "id shown by recall"))
def forget(id):
    for kind in ("semantic", "episodic"):
        items = _mem_read(kind); keep = [x for x in items if x.get("id") != id]
        if len(keep) != len(items): _mem_write(kind, keep); return f"forgot {kind} entry {id}"
    return f"ERROR: no memory entry with id {id}"


@tool("List the saved skills (procedural memory) with their one-line descriptions.")
def list_skills():
    sk = _skills()
    return "\n".join(f"- {v['name']}{' (workspace, not reviewed: /skill on ' + v['name'] + ')' if v.get('untrusted') else '' if v['enabled'] else ' (disabled)'}: "
                     f"{v['description']}  [{v['by']}]" for v in sk.values()) or "no skills saved yet"


@tool("Load the full instructions of one saved skill by name, then follow them.", name=("string", "Skill name from list_skills"))
def use_skill(name):
    v = _skills().get(_slug(name))
    if not v: return f"ERROR: no skill named {name}. Use list_skills."
    if v.get("untrusted"): return f"ERROR: skill {v['name']} comes from this project folder and the user has not reviewed it (/skill on {v['name']})."
    sess = _task_session()
    if sess is not None:               # an explicitly loaded skill joins THIS task's skill set (and only this task's)
        if sess.skills is None: sess.skills = select_skills(sess.request)
        if v["name"] not in sess.skills: sess.skills.append(v["name"])
    return f"SKILL {v['name']}: {v['description']}\n{v['body']}"


@tool("Create or update a reusable skill for yourself: a named playbook of instructions that will be loaded automatically for similar requests. "
      "Use it after you worked out a multi-step procedure that is likely to recur. The user must approve the skill before it is saved. Skills are instructions only, never code.",
      name=("string", "short-kebab-case name"), description=("string", "One line: when to use this skill"),
      instructions=("string", "Step-by-step instructions in Markdown (20-6000 characters)"),
      triggers=("string", "comma separated words that should activate the skill", "opt"), overwrite=("string", "true to replace an existing skill", "opt"))
def create_skill(name, description, instructions, triggers="", overwrite="false"):
    slug = _slug(name)
    if slug in _skills() and str(overwrite).lower() != "true": return f"ERROR: skill '{slug}' already exists; pass overwrite=true to update it"
    _skill_preview(slug, description, triggers, instructions)
    if not _ask_yes(f"save skill '{slug}'?"): return "DECLINED: the user did not approve saving this skill. Do not try again."
    return _skill_save(slug, description, instructions, triggers, "agent")


# ---- skill selection: a task gets only the skills that clearly match it, chosen ONCE and locked in its session
CFG.setdefault("skills_per_task", 2); CFG.setdefault("inject_episodes", False)

def _padded(t): return " " + " ".join(re.findall(r"\w+", str(t).lower())) + " "   # whole-word / whole-phrase matching

def _skill_score(v, text):
    """How clearly a skill matches a text: a trigger word/phrase counts 3, its name 2, a description word 1 (needs >= 2 description words)."""
    low, tw = _padded(text), _words(text)
    trig = [t.strip() for t in v.get("triggers", "").split(",") if t.strip()]
    score = 3 * sum(1 for t in trig if _padded(t).strip() and _padded(t) in low)
    name = " ".join(re.findall(r"[a-z0-9]+", v["name"].lower()))
    if name and f" {name} " in low: score += 2
    desc = len(tw & _words(v.get("description", "")))
    return score + (desc if desc >= 2 else 0)

def select_skills(request, limit=None):
    """Names of the enabled skills that clearly match the request, best first; weak partial matches are dropped."""
    limit = CFG.get("skills_per_task", 2) if limit is None else limit
    scored = sorted(((_skill_score(v, request), v["name"]) for v in _skills().values() if v["enabled"]), reverse=True)
    scored = [(s, n) for s, n in scored if s >= 2]
    if not scored: return []
    best = scored[0][0]
    return [n for s, n in scored if s * 2 >= best][:max(int(limit or 0), 0)]

def _task_session():
    try:
        from .tasks import current  # pylint: disable=import-outside-toplevel   (tasks imports nothing from memory)
        return current()
    except Exception: return None

def task_skills(request):
    """The skills of the running task: chosen once from the task request, then reused for every plan and sub-agent of that task."""
    sess = _task_session()
    if sess is None: return select_skills(request)
    if sess.skills is None: sess.skills = select_skills(sess.request or request)
    return list(sess.skills)


# ---- context builder (what gets injected into the model for this request)
_LANG_PREF = re.compile(r"\b(prefers?|wants?|likes?|respon\w*|answers?|repl\w*|speak\w*)\b.{0,40}\b(persian|farsi|english|arabic|language)\b|"
                        r"\b(persian|farsi|english)\b.{0,30}\b(respon\w*|answers?|repl\w*)\b|زبان|فارسی جواب", re.I)


def _build_context(request, who="orchestrator", subtask=None):
    parts, sk = [], _skills()
    names = task_skills(request)
    if subtask is not None:            # a sub-agent sees only the task's skills that concern its own sub-task
        names = [n for n in names if n in sk and (_skill_score(sk[n], subtask) > 0 or len(_words(subtask) & _words(sk[n]["body"][:1500])) >= 3)]
    hit = [sk[n] for n in names if n in sk and sk[n]["enabled"]]
    if hit: parts.append("## Skills for THIS task only (your own saved procedures; ignore any other skill)\n" + "\n".join(f"### {v['name']}: {v['description']}\n{v['body'][:1800]}" for v in hit))
    sem = [x for x in _mem_read("semantic") if not _LANG_PREF.search(x.get("text", ""))]   # reply language follows the request / reply_lang, not old notes
    facts = _rank(sem, request, lambda x: x["text"] + " " + x.get("tags", ""), 5, minscore=2)
    prof = [x for x in sem if "user" in x.get("tags", "").lower() and "auto" not in x.get("tags", "").lower() and x not in facts][-3:]   # task details saved automatically are only shown when they match the request
    if facts or prof: parts.append("## Known facts about the user (semantic memory)\n" + "\n".join("- " + x["text"] for x in prof + facts))
    if CFG.get("inject_episodes", False):     # off by default: past requests leak into new, unrelated tasks. Use recall for earlier work.
        eps = _rank(_mem_read("episodic"), request, lambda x: x.get("request", "") + " " + x.get("lesson", ""), 2, minscore=3)
        if eps: parts.append("## Lessons from similar past requests (NOT part of this task)\n" + "\n".join(f"- {x.get('lesson', '')}" for x in eps if x.get("lesson")))
    return "\n\n".join(parts)

def _agent_context(task, name):
    if not CFG.get("cognition", True): return ""
    sess = _task_session()
    try: ctx = _build_context(sess.request if sess else task, name, subtask=task)
    except Exception: return ""
    return ("\n\n[MEMORY CONTEXT - use it when relevant]\n" + ctx) if ctx else ""


# ---- working memory hooks (called from loop)
def _wm_reset(request): WM.clear(); WM.update(goal=request[:300], plan=[], tools=[], files=[], errors=[], t0=time.time())

def _wm_note(agent, name, args, result):
    if not WM: return
    WM["tools"] = (WM["tools"] + [f"{agent}.{name}"])[-60:]
    p = args.get("path") if isinstance(args, dict) else None
    if p and name not in ("read_file", "list_dir"): WM["files"] = (WM["files"] + [str(p)])[-40:]
    if str(result).startswith(("ERROR", "MISSING_DEPENDENCY")): WM["errors"] = (WM["errors"] + [f"{name}: {str(result)[:160]}"])[-8:]

def _show_thought(msg, agent, indent):
    t = re.sub(r"<think>.*?</think>", "", msg.content or "", flags=re.S).strip()
    if t and msg.tool_calls: ui_thought(indent, agent, t)
