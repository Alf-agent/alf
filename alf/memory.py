"""Working, episodic, semantic and procedural memory (skills)."""
import datetime
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from .cognition import ui_thought
from .core import CFG, ROOT, tool

MEM_DIR = Path(os.getenv("AGENT_MEMORY_DIR", str(Path.home() / ".agent_memory"))).expanduser()

CFG.setdefault("cognition", True); CFG.setdefault("ctx_chars", 24000); CFG.setdefault("auto_skill", True)

WM = {}   # working memory: the state of the request that is being processed right now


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

def _mem_read(kind):
    f, out = _mem_file(kind), []
    if f.exists():
        for ln in f.read_text(encoding="utf-8").splitlines():
            try: out.append(json.loads(ln))
            except Exception: pass
    return out

def _mem_write(kind, items):
    _mem_file(kind).write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")

def _mem_add(kind, item, cap=500): _mem_write(kind, (_mem_read(kind) + [item])[-cap:])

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
def _skill_dirs(): return [MEM_DIR / "skills", ROOT / ".agent" / "skills"]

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
                try: sk = _skill_parse(f); out[sk["name"]] = sk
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
    for ln in str(instructions).strip().splitlines()[:12]: print("      | " + ln[:140])


@tool("Save a stable fact or preference to long-term semantic memory (about the user, their projects, tools or conventions). Never store secrets.",
      fact=("string", "One short, self-contained sentence"), tags=("string", "comma separated tags, e.g. user,project:blog", "opt"))
def remember(fact, tags=""): return _sem_add(fact, tags, "agent")


@tool("Search long-term memory: semantic facts, past requests (episodic) and saved skills. Use it when the request refers to earlier work, preferences or conventions.",
      query=("string", "What to look for"), kind=("string", "all | semantic | episodic | skills", "opt"))
def recall(query, kind="all"):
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
    return "\n".join(f"- {v['name']}{'' if v['enabled'] else ' (disabled)'}: {v['description']}  [{v['by']}]" for v in sk.values()) or "no skills saved yet"


@tool("Load the full instructions of one saved skill by name, then follow them.", name=("string", "Skill name from list_skills"))
def use_skill(name):
    v = _skills().get(_slug(name))
    return f"SKILL {v['name']}: {v['description']}\n{v['body']}" if v else f"ERROR: no skill named {name}. Use list_skills."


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


# ---- context builder (what gets injected into the model for this request)
def _build_context(request, who="orchestrator"):
    parts, sk = [], [v for v in _skills().values() if v["enabled"]]
    hit = _rank(sk, request, lambda v: f"{v['name']} {v['description']} {v['triggers']}", 3)
    if hit: parts.append("## Skills to follow (your own saved procedures)\n" + "\n".join(f"### {v['name']}: {v['description']}\n{v['body'][:1800]}" for v in hit))
    rest = [v["name"] for v in sk if v not in hit]
    if rest and who == "orchestrator": parts.append("Other skills (load with use_skill): " + ", ".join(rest[:20]))
    sem = _mem_read("semantic")
    facts = _rank(sem, request, lambda x: x["text"] + " " + x.get("tags", ""), 5)
    prof = [x for x in sem if "user" in x.get("tags", "").lower() and "auto" not in x.get("tags", "").lower() and x not in facts][-3:]   # task details saved automatically are only shown when they match the request
    if facts or prof: parts.append("## Known facts (semantic memory)\n" + "\n".join("- " + x["text"] for x in prof + facts))
    eps = _rank(_mem_read("episodic"), request, lambda x: x.get("request", "") + " " + x.get("lesson", ""), 2, minscore=2)
    if eps: parts.append("## Similar past requests (episodic memory)\n" + "\n".join(f"- {x['ts']}: '{x['request'][:120]}' -> {x.get('verdict', '?')}. {x.get('lesson', '')}" for x in eps))
    return "\n\n".join(parts)

def _agent_context(task, name):
    if not CFG.get("cognition", True): return ""
    try: ctx = _build_context(task, name)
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
