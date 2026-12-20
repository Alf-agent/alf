"""Understand a project's code and architecture with the CURRENT model (local or cloud).

1. A static scan (no model): files, languages, symbols, imports -> internal dependency graph, entry points, core modules.
2. explain_code: picks the files that matter for the question, sends a map + focused excerpts to the model that is
   assigned right now (the /model choice, or the sub-agent's own model), sized to fit small local context windows.
   Architecture questions first build short per-file summaries (cached by file content) and answer from those.
"""
import ast
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path
from . import core, settings
from .core import CFG, tool

COMMANDS = core.__dict__.setdefault("COMMANDS", {})
CFG.setdefault("code_ctx_chars", 12000)        # code + map sent in one model call (keep it small for local models)
CFG.setdefault("code_max_files", 600)          # files scanned at most
CFG.setdefault("code_summary_files", 8)        # files summarized for an architecture answer
settings.SCALARS.update({"code_ctx_chars": "int", "code_max_files": "int", "code_summary_files": "int"})

LANGS = {".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript", ".tsx": "typescript",
         ".vue": "vue", ".svelte": "svelte", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin", ".scala": "scala", ".swift": "swift",
         ".rb": "ruby", ".php": "php", ".cs": "csharp", ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp", ".hpp": "cpp", ".m": "objc",
         ".sh": "shell", ".lua": "lua", ".dart": "dart", ".ex": "elixir", ".exs": "elixir"}
CONFIG_FILES = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "package.json", "tsconfig.json", "go.mod", "Cargo.toml", "pom.xml",
                "build.gradle", "build.gradle.kts", "Gemfile", "composer.json", "Makefile", "Dockerfile", "docker-compose.yml", "docker-compose.yaml")
SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "venv", ".venv", "env", "__pycache__", "dist", "build", "out", "target", ".next", ".nuxt", ".alf", ".agent",
             "graphify-out", ".idea", ".vscode", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", "coverage", ".gradle", "Pods", "vendor", "site-packages"}
_JS_EXT = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte")
_SYM = {
    "javascript": [r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)", r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(\w+)",
                   r"^\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>"],
    "typescript": [r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)", r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+(\w+)",
                   r"^\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>", r"^\s*export\s+(?:interface|type|enum)\s+(\w+)"],
    "go": [r"^func\s+(?:\([^)]*\)\s*)?(\w+)", r"^type\s+(\w+)\s+(?:struct|interface)"],
    "rust": [r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(\w+)", r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait)\s+(\w+)"],
}
_SYM_GENERIC = [r"^\s*(?:public\s+|private\s+|protected\s+|internal\s+|abstract\s+|final\s+|sealed\s+|data\s+|open\s+|static\s+)*(?:class|interface|enum|struct|object|trait|protocol|module)\s+(\w+)",
                r"^\s*(?:def|function|func|fn|fun|sub)\s+(\w+)"]
_IMP = {
    "javascript": r"""(?:import\s[^'"]*?from\s*|import\s*\(?\s*|require\(\s*)['"]([^'"]+)['"]""",
    "go": r'^\s*(?:import\s+)?(?:\w+\s+)?"([\w./-]+)"', "rust": r"^\s*use\s+([\w:]+)", "java": r"^\s*import\s+(?:static\s+)?([\w.]+)",
}
_STOP = set("the a an and or to of in on for with is are was be it this that how what where which who why does do did can could should would into from "
            "about code project file files function functions class classes module modules work works use used using explain show tell me my our".split())
_ARCH = re.compile(r"\b(architecture|architectural|overview|structure|structured|design|organi[sz]ed|organi[sz]ation|big picture|high.level|components?|layers?|"
                   r"modules?|how (?:does|do) (?:the |this |it )?(?:project|app|application|system|code ?base|repo)|what does (?:this|the) (?:project|repo|code ?base|app) do|"
                   r"معماری|ساختار)\b", re.I)
_CACHE = {}


def _words(t):
    out = set()
    for w in re.findall(r"[A-Za-z][A-Za-z0-9]+|[\u0600-\u06ff]{2,}", str(t)):
        parts = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", w) or [w]
        out.update(p.lower() for p in parts + [w] if len(p) >= 3)
    return out - _STOP


# ---------------------------------------------------------------- static scan
def _files(root):
    out, cap = [], int(CFG.get("code_max_files", 600) or 600)
    stack = [root]
    while stack and len(out) < cap:
        d = stack.pop()
        try: entries = sorted(d.iterdir(), key=lambda p: p.name)
        except OSError: continue
        for p in entries:
            if p.is_symlink(): continue            # a repo symlink could point at ~/.netrc or loop forever: never followed
            try:
                if p.is_dir():
                    if p.name not in SKIP_DIRS and not p.name.endswith(".egg-info") and not p.name.startswith("."): stack.append(p)
                elif p.suffix.lower() in LANGS and p.stat().st_size < 400_000:
                    out.append(p)
                    if len(out) >= cap: break
            except OSError: continue
    return sorted(out)


def _py_info(text):
    info = {"doc": "", "symbols": [], "imports": [], "main": False}
    try: tree = ast.parse(text)
    except (SyntaxError, ValueError): return _regex_info(text, "python")
    info["doc"] = (ast.get_docstring(tree) or "").strip().split("\n", 1)[0][:160]
    info["main"] = any(isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name) and n.test.left.id == "__name__"
                       for n in tree.body)
    for n in tree.body:
        if isinstance(n, ast.ClassDef):
            meths = [m.name for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith("__")]
            info["symbols"].append(f"class {n.name}" + (f"({', '.join(meths[:8])}{', …' if len(meths) > 8 else ''})" if meths else ""))
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            info["symbols"].append(f"def {n.name}")
    for n in ast.walk(tree):
        if isinstance(n, ast.Import): info["imports"] += [(0, a.name, []) for a in n.names]
        elif isinstance(n, ast.ImportFrom): info["imports"].append((n.level or 0, n.module or "", [a.name for a in n.names]))
    return info


def _regex_info(text, lang):
    info = {"doc": "", "symbols": [], "imports": [], "main": False}
    head = text.lstrip()[:600]
    m = re.match(r'^(?:#!.*\n)?\s*(?://+|#+|/\*+|\*|--|""")\s*(.+)', head)
    if m: info["doc"] = m.group(1).strip(" */\"")[:160]
    pats = _SYM.get(lang, _SYM_GENERIC)
    seen = set()
    for ln in text.splitlines():
        for p in pats:
            mm = re.match(p, ln)
            if mm and mm.group(1) not in seen and not mm.group(1).startswith("_"):
                seen.add(mm.group(1)); info["symbols"].append(mm.group(1))
    key = "javascript" if lang in ("javascript", "typescript", "vue", "svelte") else lang
    if key in _IMP: info["imports"] = [(0, x, []) for x in re.findall(_IMP[key], text, re.M)]
    info["main"] = bool(re.search(r"^func main\(|^fn main\(|static void main\(|^int main\(", text, re.M))
    return info


def _modname(rel):
    parts = list(Path(rel).with_suffix("").parts)
    if parts and parts[0] == "src": parts = parts[1:]
    if parts and parts[-1] == "__init__": parts = parts[:-1]
    return ".".join(parts)


def _resolve_py(rel, level, mod, names, index):
    if level:
        pkg = _modname(rel).split(".")
        if not rel.endswith("__init__.py"): pkg = pkg[:-1]
        pkg = pkg[:len(pkg) - (level - 1)] if level > 1 else pkg
        base = ".".join(pkg + ([mod] if mod else []))
    else: base = mod
    hits = [index[f"{base}.{n}"] for n in names if f"{base}.{n}" in index] if names else []
    if hits: return hits
    parts = base.split(".")
    while parts:
        if ".".join(parts) in index: return [index[".".join(parts)]]
        parts.pop()
    return []


def _resolve_js(rel, spec, known):
    if not spec.startswith("."): return []
    base = os.path.normpath(os.path.join(os.path.dirname(rel), spec)).replace("\\", "/")
    for c in [base] + [base + e for e in _JS_EXT] + [f"{base}/index{e}" for e in _JS_EXT]:
        if c in known: return [c]
    return []


def _is_test(path):
    return bool(re.search(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$|_test\.\w+$|\.(test|spec)\.\w+$", path))


def _entries(root, files):
    out = []
    pp = root / "pyproject.toml"
    if pp.is_file():
        m = re.search(r"\[project\.scripts\](.*?)(?:\n\[|\Z)", pp.read_text(encoding="utf-8", errors="ignore"), re.S)
        if m: out += [f"script {k.strip()} -> {v.strip().strip(chr(34))}" for k, _, v in (ln.partition("=") for ln in m.group(1).splitlines()) if v.strip()]
    pj = root / "package.json"
    if pj.is_file():
        try:
            d = json.loads(pj.read_text(encoding="utf-8"))
            if d.get("main"): out.append(f"main -> {d['main']}")
            b = d.get("bin")
            if isinstance(b, dict): out += [f"bin {k} -> {v}" for k, v in b.items()]
            elif b: out.append(f"bin -> {b}")
            out += [f"npm run {k}: {v}" for k, v in list((d.get("scripts") or {}).items())[:6]]
        except Exception: pass
    out += [f"runnable: {f['path']}" for f in files if (f["main"] or Path(f["path"]).name in ("__main__.py", "manage.py", "main.go", "main.rs")) and not _is_test(f["path"])]
    return out[:15]


def scan(root=None):
    """Static map of the project (cached until a source file changes)."""
    root = Path(root or core.ROOT).resolve()
    paths = _files(root)
    stamp = (len(paths), max((p.stat().st_mtime for p in paths), default=0))
    hit = _CACHE.get(str(root))
    if hit and hit["stamp"] == stamp: return hit
    files = []
    for p in paths:
        rel = p.relative_to(root).as_posix(); lang = LANGS[p.suffix.lower()]
        text = p.read_text(encoding="utf-8", errors="ignore")
        info = _py_info(text) if lang == "python" else _regex_info(text, lang)
        files.append({"path": rel, "lang": lang, "lines": text.count("\n") + 1, **info})
    index = {_modname(f["path"]): f["path"] for f in files if f["lang"] == "python"}
    known = {f["path"] for f in files}
    for f in files:
        deps = []
        for level, mod, names in f.pop("imports"):
            if f["lang"] == "python": deps += _resolve_py(f["path"], level, mod, names, index)
            elif f["lang"] in ("javascript", "typescript", "vue", "svelte"): deps += _resolve_js(f["path"], mod, known)
        f["deps"] = sorted(set(d for d in deps if d != f["path"]))
    used = {}
    for f in files:
        for d in f["deps"]: used[d] = used.get(d, 0) + 1
    for f in files: f["used_by"] = used.get(f["path"], 0)
    langs = {}
    for f in files: langs.setdefault(f["lang"], [0, 0]); langs[f["lang"]][0] += 1; langs[f["lang"]][1] += f["lines"]
    m = {"root": str(root), "stamp": stamp, "files": files, "langs": langs, "entries": _entries(root, files),
         "configs": [c for c in CONFIG_FILES if (root / c).is_file()], "truncated": len(paths) >= int(CFG.get("code_max_files", 600) or 600)}
    _CACHE[str(root)] = m
    return m


def _cycles(files):
    deps = {f["path"]: set(f["deps"]) for f in files}
    return sorted({tuple(sorted((a, b))) for a, ds in deps.items() for b in ds if a in deps.get(b, ())})[:8]


def render_map(m, limit=None, focus=()):
    """The project map as compact text (focus files first and in full detail)."""
    limit = limit or int(CFG.get("code_ctx_chars", 12000))
    files, focus = m["files"], set(focus)
    total = sum(v[1] for v in m["langs"].values())
    out = [f"PROJECT {Path(m['root']).name}: {len(files)} source files, {total} lines"
           + (" (scan truncated)" if m["truncated"] else ""),
           "languages: " + ", ".join(f"{k} {v[0]} files/{v[1]} lines" for k, v in sorted(m["langs"].items(), key=lambda kv: -kv[1][1]))]
    if m["configs"]: out.append("config: " + ", ".join(m["configs"]))
    if m["entries"]: out.append("entry points: " + "; ".join(m["entries"]))
    hubs = sorted((f for f in files if f["used_by"]), key=lambda f: -f["used_by"])[:8]
    if hubs: out.append("core modules (imported by most files): " + ", ".join(f"{f['path']} ({f['used_by']})" for f in hubs))
    cyc = _cycles(files)
    if cyc: out.append("import cycles: " + "; ".join(f"{a} <-> {b}" for a, b in cyc))
    out.append("")
    order = sorted(files, key=lambda f: (f["path"] not in focus, str(Path(f["path"]).parent), f["path"]))
    cur_dir = None
    for f in order:
        d = str(Path(f["path"]).parent)
        if d != cur_dir and f["path"] not in focus: out.append(f"[{d}/]"); cur_dir = d
        detail = f["path"] in focus
        syms = f["symbols"][:30 if detail else 8]
        line = f"  {f['path']} ({f['lines']} lines)" + (f" - {f['doc']}" if f["doc"] else "")
        if syms: line += "\n      defines: " + ", ".join(syms) + (" …" if len(f["symbols"]) > len(syms) else "")
        if f["deps"]: line += "\n      imports: " + ", ".join(f["deps"][:12 if detail else 6])
        out.append(line)
        if sum(len(x) + 1 for x in out) > limit:
            out.append(f"  … ({len(files) - order.index(f) - 1} more files; ask about them by name)"); break
    return "\n".join(out)[:limit]


# ---------------------------------------------------------------- picking and excerpting code for a question
def rank_files(m, question, n=6):
    q = _words(question)
    named = [f for f in m["files"] if f["path"] in question or (Path(f["path"]).name in question and len(Path(f["path"]).name) > 4)]
    scored = []
    for f in m["files"]:
        s = 3 * len(q & _words(f["path"])) + 2 * len(q & _words(" ".join(f["symbols"]))) + len(q & _words(f["doc"]))
        s += math.log1p(f["used_by"]) * (1.5 if _ARCH.search(question) else 0.3)
        if _is_test(f["path"]) and not re.search(r"\btests?\b|\bspec", question, re.I): s *= 0.3     # tests only when the question is about tests
        if s > 0: scored.append((s, f["path"]))
    scored.sort(reverse=True)
    out = [f["path"] for f in named]
    for _, p in scored:
        if p not in out: out.append(p)
    return out[:n]


_SIG = re.compile(r"^\s*(?:@|(?:export\s+)?(?:async\s+)?(?:def|class|function|func|fn|fun|interface|type|struct|enum|trait|impl|public|private|protected)\b)")


def excerpt(text, question, budget):
    """The whole file if it fits, else its signatures plus the lines that mention the question's words (with context)."""
    if len(text) <= budget: return text
    lines, q = text.splitlines(), _words(question)
    keep = set()
    for i, ln in enumerate(lines):
        if _SIG.match(ln): keep.add(i)
        if q & _words(ln): keep.update(range(max(i - 3, 0), min(i + 4, len(lines))))
    out, last = [], -2
    for i in sorted(keep):
        if i != last + 1: out.append("   ...")
        out.append(f"{i + 1:5}| {lines[i]}"); last = i
        if sum(len(x) + 1 for x in out) > budget: out.append("   ... (truncated)"); break
    return "\n".join(out)[:budget]


# ---------------------------------------------------------------- the model call (always the CURRENT model)
def model_info():
    """(client, model, label) of the model that is assigned right now: the running sub-agent's own model, else the /model choice."""
    try:
        from . import models  # pylint: disable=import-outside-toplevel
        prov = getattr(models.current_agent(), "llm", None)
        if prov is not None: return prov.client, prov.model, f"{prov.model} (sub-agent {prov.name})"
    except Exception: pass
    return core.client, CFG["model"], CFG["model"]


def ask_model(system, user):
    c, model, _ = model_info()
    r = c.chat.completions.create(model=model, temperature=0.1, messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    return re.sub(r"<think>.*?</think>", "", next(iter(r.choices)).message.content or "", flags=re.S).strip()


def _summary_file(root):
    return settings.global_dir() / "code_summaries" / (hashlib.sha1(str(root).encode()).hexdigest()[:16] + ".json")


def summarize_files(m, paths, progress=print):
    """One-paragraph role summary per file, made by the current model and cached by file content + model."""
    root, f_cache = Path(m["root"]), _summary_file(m["root"])
    try: cache = json.loads(f_cache.read_text(encoding="utf-8"))
    except Exception: cache = {}
    _, model, _ = model_info()
    budget, out, changed = int(CFG.get("code_ctx_chars", 12000)), {}, False
    for i, p in enumerate(paths, 1):
        text = (root / p).read_text(encoding="utf-8", errors="ignore")
        key = hashlib.sha1((model + "\0" + text).encode()).hexdigest()
        if cache.get(p, {}).get("key") == key: out[p] = cache[p]["summary"]; continue
        progress(f"    ⎿  reading {p} ({i}/{len(paths)}) with {model}")
        try:
            s = ask_model("You are a senior engineer reading one source file of a larger project. Be factual; never invent code that is not shown.",
                          f"File: {p}\n```\n{excerpt(text, '', budget - 600)}\n```\n\nIn at most 4 short bullet points: the file's responsibility, its key "
                          "classes/functions, what it depends on and what it provides to the rest of the project.")
        except Exception as e:
            s = f"(summary failed: {type(e).__name__})"
        out[p] = s[:900]; cache[p] = {"key": key, "summary": out[p], "ts": time.time()}; changed = True
    if changed:
        f_cache.parent.mkdir(parents=True, exist_ok=True); f_cache.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return out


@tool("Static map of the project's code (no model call): languages, entry points, core modules, import cycles, and per file its purpose, "
      "classes/functions and internal imports. Use it first to orient yourself in a codebase.",
      path=("string", "Folder inside the workspace (default '.')", False), focus=("string", "Optional file paths to show in full detail, comma separated", False))
def code_map(path=".", focus=""):
    root = core.safe(path or ".")
    if not root.is_dir(): return f"ERROR: {path} is not a folder"
    m = scan(root)
    if not m["files"]: return f"no source files found under {path}"
    return render_map(m, focus=[x.strip() for x in str(focus).split(",") if x.strip()])


@tool("Answer a question about the project's code or architecture using the CURRENT model: it builds the project map, picks the relevant files, "
      "reads focused excerpts and explains with file references. For 'explain the architecture', 'how does X work', 'where is Y handled', 'what calls Z'.",
      question=("string", "The question about the code"), path=("string", "Folder inside the workspace (default '.')", False),
      depth=("string", "auto | quick | deep (deep = summarize the key files first; best for architecture questions)", False))
def explain_code(question, path=".", depth="auto"):
    root = core.safe(path or ".")
    if not root.is_dir(): return f"ERROR: {path} is not a folder"
    m = scan(root)
    if not m["files"]: return f"no source files found under {path}"
    budget = int(CFG.get("code_ctx_chars", 12000))
    arch = depth == "deep" or (depth in ("", "auto") and bool(_ARCH.search(question)))
    picks = rank_files(m, question, n=int(CFG.get("code_summary_files", 8)) if arch else 6)
    parts = [render_map(m, limit=int(budget * (0.35 if arch else 0.3)), focus=picks)]
    if arch:
        hubs = [f["path"] for f in sorted(m["files"], key=lambda f: -f["used_by"]) if f["used_by"]]
        entry = [f["path"] for f in m["files"] if f["main"] and not _is_test(f["path"])]
        keys = list(dict.fromkeys(picks + entry + hubs))[:int(CFG.get("code_summary_files", 8))]
        sums = summarize_files(m, keys)
        parts.append("FILE SUMMARIES:\n" + "\n\n".join(f"## {p}\n{s}" for p, s in sums.items()))
    room = budget - sum(len(x) for x in parts)
    if room > 800:
        per = max(room // max(len(picks[:4]), 1), 600)
        for p in picks[:4]:
            text = (root / p).read_text(encoding="utf-8", errors="ignore")
            parts.append(f"FILE {p}:\n```\n{excerpt(text, question, per - 40)}\n```")
            room -= per
            if room < 600: break
    ctx = "\n\n".join(parts)[:budget + 2000]
    try:
        ans = ask_model("You explain a software project to a developer. Use ONLY the map, summaries and code shown; cite file paths (and line numbers when shown). "
                        "If something is not visible in the material, say which file to look at instead of guessing. Be concise and structured.",
                        f"{ctx}\n\nQUESTION: {question}")
    except Exception as e:
        return f"ERROR: the model ({model_info()[2]}) failed: {type(e).__name__}: {str(e)[:200]}. The static map:\n\n" + render_map(m, limit=4000)
    return ans + "\n\nFiles consulted: " + ", ".join(picks) + f"\n(model: {model_info()[2]})"


def _code_cmd(arg):
    """/code                 project map (no model)
       /code <question>      explain the code with the current model"""
    arg = (arg or "").strip()
    if not arg: print(code_map(".")); return
    deep = arg.startswith("--deep ")
    q = arg[len("--deep "):] if deep else arg
    print(f"  reading the code with {model_info()[2]} …")
    res = explain_code(q, ".", "deep" if deep else "auto")
    try:
        from .cognition import ui_answer  # pylint: disable=import-outside-toplevel
        ui_answer(res)
    except Exception: print(res)
COMMANDS["/code"] = _code_cmd
