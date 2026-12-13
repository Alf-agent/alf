#!/usr/bin/env python3
"""Split the single-file agent into the `alf` package.

usage: python3 modularize.py [agent.py] [--keep]
  writes ./alf/*.py, pyproject.toml and tests/test_smoke.py; the old file is saved as agent.py.monolith.bak
  and agent.py becomes a 3-line launcher (use --keep to leave agent.py untouched)."""
import ast, re, symtable, sys, shutil, py_compile
from collections import defaultdict
from pathlib import Path

GROUPS = {
 "core": "CFG client ROOT REG tool schema safe confirm as_list",
 "deps": "DEPS PENDING MissingDependency have need install_argv install_hint resolve_key stt_key announce_missing install_package",
 "fs": "write_file read_file list_dir make_dir copy_path move_path delete_path search_in_files run_command ask_user",
 "web": "check_url http_get web_search fetch_url download_file parse_repo gh_json github_search github_clone github_download_file github_release_download extract_archive",
 "docs": "parse_md _RAW_EXT create_document create_spreadsheet create_presentation create_chart",
 "media": "post_json generate_image synth text_to_speech transcribe_file speech_to_text listen speak make_video _audio_secs _MOTION make_narrated_video _num _flag _GIF_MOTIONS _cut_background make_layered_gif",
 "scene": "_col _cmix _cycle _pingpong _f _LAYER_TYPES _layer_render _ACTIONS _MOODS _pose _RIG_COLORS _head_img _draw_rig _timeline _char_at _draw_character _SCENE_DOC _repair _loose _TYPE_ALIAS _STEP_ALIAS _normalize_scene make_scene _QS_ALIAS _QS_ORDER make_quick_scene",
 "music": "_apply_music _music_tail add_music",
 "agents": "Agent FS TEST_PATH NOTE_PATH DOC_PATH AGENTS ORCH",
 "memory": "MEM_DIR WM _STOP _now _words _rank _mem_file _mem_read _mem_write _mem_add _ask_yes _SECRET _sem_add _skill_dirs _slug _skill_parse _skills _skill_save _skill_preview remember recall forget list_skills use_skill create_skill _build_context _agent_context _wm_reset _wm_note _show_thought",
 "reasoning": "_llm _jparse _think _reflect _propose_skill _learn compact_history think_act_reflect",
 "cognition": "_cog_command _MEM_NOTE",
 "runner": "missing_files last_errors delegate finish short loop",
 "preflight": "GRANTED _NEEDS _CAP_DEPS image_status preflight",
 "ui": "_LOGO _ORANGE _STOPS _cmode _fg _lerp splash _boxed_input",
 "cli": "doctor HELP repl main",
}
DOCS = {"core": "Shared state: config, LLM client, workspace root, tool registry.", "deps": "Optional dependencies: detection and guarded installation.",
        "fs": "File-system and shell tools.", "web": "Web, GitHub and archive tools.", "docs": "Documents, spreadsheets, presentations and charts.",
        "media": "Images, speech, video and GIF tools.", "scene": "Procedural animated scene engine (make_scene / make_quick_scene).", "music": "Background music for videos.",
        "agents": "Agent definitions: the orchestrator and the specialist agents.", "memory": "Working, episodic, semantic and procedural memory (skills).",
        "reasoning": "Think -> Act -> Reflect around every request, learning and context compaction.", "cognition": "/memory, /skill and /cog commands and agent wiring.",
        "runner": "The tool-calling loop, delegation and finish.", "preflight": "Pre-flight capability checks before a task starts.",
        "ui": "Splash screen and prompt.", "cli": "Command line, REPL, doctor and entry point."}
NAME2MOD = {n: m for m, names in GROUPS.items() for n in names.split()}
ORDER = list(GROUPS)

def fail(msg): sys.exit("modularize: " + msg)
def to_offsets(src):
    off, pos = list(range(1)), 0
    for ln in src.split("\n"): pos += len(ln) + 1; off.append(pos)
    return off
def edit(src, repl):                       # repl: (start_offset, end_offset, text)
    for a, b, t in sorted(repl, reverse=True): src = src[:a] + t + src[b:]
    return src
def targets(t):
    if isinstance(t, ast.Name): return [t.id]
    if isinstance(t, (ast.Tuple, ast.List)): return [x for e in t.elts for x in targets(e)]
    return []
def defs_of(n):
    if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)): return {n.name}
    if isinstance(n, ast.Assign): return {x for t in n.targets for x in targets(t)}
    if isinstance(n, (ast.AugAssign, ast.AnnAssign)): return set(targets(n.target))
    if isinstance(n, (ast.For,)): return set(targets(n.target))
    return set()
def loads(node, skip_bodies=True):
    out = set()
    def visit(n):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in n.decorator_list: visit(d)
            a = n.args
            for d in list(a.defaults) + [x for x in a.kw_defaults if x]: visit(d)
            return
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load): out.add(n.id)
        for c in ast.iter_child_nodes(n): visit(c)
    visit(node); return out
def table_for(parent, node):
    cand = [t for t in parent.get_children() if t.get_name() == node.name]
    return min(cand, key=lambda t: abs(t.get_lineno() - node.lineno)) if cand else None
def table_globals(tbl, recurse=True):
    out = {s.get_name() for s in tbl.get_symbols() if s.is_referenced() and s.is_global()}
    if recurse:
        for c in tbl.get_children(): out |= table_globals(c)
    return out

def analyze(src):
    tree, st = ast.parse(src), symtable.symtable(src, "agent", "exec")
    imports, chunks, prev_mod = defaultdict(list), [], "core"
    for n in tree.body:
        start = min([n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])])
        if chunks and start <= chunks[len(chunks) - 1]["end"]:
            last = chunks[len(chunks) - 1]; last["nodes"].append(n); last["end"] = max(last["end"], n.end_lineno)
        else: chunks.append({"start": start, "end": n.end_lineno, "nodes": [n]})
    for c in chunks:
        c["defs"], c["eager"], c["lazy"], c["funcs"], c["kind"] = set(), set(), set(), {}, "code"
        for n in c["nodes"]:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                c["kind"] = "import"
                for a in n.names:
                    if isinstance(n, ast.Import):
                        bound = a.asname or a.name.split(".").pop(0); stmt = f"import {a.name}" + (f" as {a.asname}" if a.asname else "")
                    else:
                        if n.level or n.module == "__future__": continue
                        bound = a.asname or a.name; stmt = f"from {n.module} import {a.name}" + (f" as {a.asname}" if a.asname else "")
                    if stmt not in imports[bound]: imports[bound].append(stmt)
                continue
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str) and n.lineno < 6: c["kind"] = "doc"; continue
            c["defs"] |= defs_of(n); c["eager"] |= loads(n)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                t = table_for(st, n)
                if t is not None: g = table_globals(t); c["lazy"] |= g; c["funcs"][n] = g
            elif isinstance(n, ast.ClassDef):
                t = table_for(st, n)
                if t is not None: c["eager"] |= table_globals(t, False); c["lazy"] |= {x for k in t.get_children() for x in table_globals(k)}
        c["eager"] -= c["defs"]; c["lazy"] -= c["defs"]
        c["mod"] = next((NAME2MOD[d] for d in sorted(c["defs"]) if d in NAME2MOD), prev_mod) if c["kind"] == "code" else None
        if c["mod"]: prev_mod = c["mod"]
    return tree, chunks, imports

def build(src):
    tree, chunks, imports = analyze(src)
    where = {}
    for c in chunks:
        for d in c["defs"]:
            if c["mod"]: where[d] = c["mod"]
    use = defaultdict(lambda: {"eager": set(), "lazy": set()})
    for c in chunks:
        if c["mod"]: use[c["mod"]]["eager"] |= c["eager"]; use[c["mod"]]["lazy"] |= c["lazy"]
    return tree, chunks, imports, where, use
def edges(use, where, kinds=("eager", "lazy")):
    g = defaultdict(set)
    for m, u in use.items():
        for k in kinds:
            for n in u[k]:
                if n in where and where[n] != m: g[m].add(where[n])
    return g
def reach(g, a, b, seen=None):
    seen = seen or set()
    if a == b: return True
    seen.add(a)
    return any(reach(g, x, b, seen) for x in g.get(a, ()) if x not in seen)

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]; keep = "--keep" in sys.argv
    srcp = Path(next(iter(args), "agent.py"))
    if not srcp.is_file(): fail(f"{srcp} not found")
    src = srcp.read_text(encoding="utf-8")
    if "def set_root(" in src or Path("alf").exists(): fail("an alf/ package already exists (or the file is already modular)")
    # 1. ROOT assignments become set_root(...); the __main__ block becomes main()
    tree, off, repl = ast.parse(src), to_offsets(src), []
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and targets(next(iter(n.targets))) == ["ROOT"] and n.lineno > 40:
            a, b = off[n.lineno - 1] + n.col_offset, off[n.end_lineno - 1] + n.end_col_offset
            repl.append((a, b, "set_root(" + ast.get_source_segment(src, n.value) + ")"))
    src = edit(src, repl)
    src, k = re.subn(r'^if __name__ == "__main__":\n', "def main():\n", src, flags=re.M)
    if k != 1: print("note: no __main__ block found; cli.py will have no main()")
    # 2. analysis; localize imports that would create cycles
    tree, chunks, imports, where, use = build(src)
    g = edges(use, where, ("eager",))
    for m in list(g):
        if reach(g, m, m, None) and any(reach(g, x, m) for x in g[m]): fail("circular import between eager definitions around module " + m)
    local = defaultdict(lambda: defaultdict(set))          # function node -> module -> names
    for m in ORDER:
        for c in [c for c in chunks if c["mod"] == m]:
            for fn, names in c["funcs"].items():
                for nme in names:
                    d = where.get(nme)
                    if not d or d == m: continue
                    if nme in use[m]["eager"] or reach(g, d, m): 
                        if reach(g, d, m): local[fn][d].add(nme); continue
                    g[m].add(d)
    if local:
        lines, ins = src.split("\n"), []
        for fn, bymod in local.items():
            body = fn.body; first = next(iter(body))
            doc = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str)
            anchor = next(iter(body[1:]), None) if doc else None
            imp = [f"from .{d} import {', '.join(sorted(ns))}" for d, ns in sorted(bymod.items())]
            if first.lineno == fn.lineno and not doc:      # one-line function: split the line
                ln = lines[fn.lineno - 1]; col = first.col_offset
                ins.append((fn.lineno - 1, "replace", ln[:col].rstrip() + "\n" + "\n".join(" " * (fn.col_offset + 4) + i for i in imp) + "\n" + " " * (fn.col_offset + 4) + ln[col:]))
            else:
                at = (anchor.lineno - 1) if anchor else first.lineno - 1 if not doc else first.end_lineno
                ind = " " * ((anchor or first).col_offset if (anchor or not doc) else first.col_offset)
                ins.append((at, "insert", "\n".join(ind + i for i in imp)))
        for at, how, text in sorted(ins, key=lambda t: t[:1], reverse=True):
            if how == "replace": lines[at] = text
            else: lines.insert(at, text)
        src = "\n".join(lines)
        tree, chunks, imports, where, use = build(src)
    g = edges(use, where)
    # 3. write the package
    pkg = Path("alf"); pkg.mkdir()
    lines = src.split("\n"); written, prev_end = {}, 0
    texts = defaultdict(list)
    for c in chunks:
        seg = "\n".join(lines[prev_end:c["end"]]); prev_end = c["end"]
        if c["mod"]: texts[c["mod"]].append(seg.strip("\n") if not texts[c["mod"]] else seg.rstrip("\n"))
    SET_ROOT = ('\n\ndef set_root(path):\n    """Change the workspace root everywhere (every module keeps its own copy of ROOT)."""\n    global ROOT\n'
                '    ROOT = Path(path).expanduser().resolve(); ROOT.mkdir(parents=True, exist_ok=True)\n    prefix = __name__.rsplit(".", 1).pop(0) + "."\n'
                '    for name, mod in list(sys.modules.items()):\n        if name.startswith(prefix) and hasattr(mod, "ROOT"): mod.ROOT = ROOT\n    return ROOT\n')
    mods = [m for m in ORDER if texts.get(m)]
    for m in mods:
        names = use[m]["eager"] | use[m]["lazy"]
        ext = []
        for n in sorted(names):
            if n in imports and where.get(n) in (None, m): ext += [s for s in imports[n] if s not in ext]
        if m == "core":
            for s in ("import sys", "from pathlib import Path"):
                if s not in ext: ext.append(s)
        byd = defaultdict(set)
        for n in names:
            if n in where and where[n] != m: byd[where[n]].add(n)
        head = [f'"""{DOCS.get(m, m)}"""'] + sorted(ext, key=lambda s: (s.startswith("from"), s)) + [f"from .{d} import {', '.join(sorted(ns))}" for d, ns in sorted(byd.items())]
        body = "\n\n".join(texts[m]).strip("\n")
        if m == "core": body += SET_ROOT
        if m == "cli": head.append("from . import " + ", ".join(x for x in mods if x not in ("core", "cli")) + "  # noqa: F401  (importing registers the tools)")
        (pkg / f"{m}.py").write_text("\n".join(head) + "\n\n" + body + "\n", encoding="utf-8")
        py_compile.compile(str(pkg / f"{m}.py"), cfile="/tmp/_alf_check.pyc", doraise=True)
    (pkg / "__init__.py").write_text('"""Alf: a local multi-agent assistant."""\n__version__ = "0.1.0"\n', encoding="utf-8")
    (pkg / "__main__.py").write_text("from .cli import main\n\nmain()\n", encoding="utf-8")
    Path("pyproject.toml").write_text('[build-system]\nrequires = ["setuptools>=61"]\nbuild-backend = "setuptools.build_meta"\n\n[project]\nname = "alf-agent"\nversion = "0.1.0"\n'
        'requires-python = ">=3.9"\ndependencies = ["openai"]\n\n[project.scripts]\nalf = "alf.cli:main"\n\n[tool.setuptools]\npackages = ["alf"]\n', encoding="utf-8")
    Path("tests").mkdir(exist_ok=True)
    Path("tests/test_smoke.py").write_text('import tempfile, unittest\n\n\nclass Smoke(unittest.TestCase):\n    def test_tools_registered(self):\n        from alf import cli, core\n        self.assertGreater(len(core.REG), 20)\n\n'
        '    def test_workspace_guard(self):\n        from alf import core\n        core.set_root(tempfile.mkdtemp())\n        with self.assertRaises(ValueError): core.safe("../../etc/passwd")\n\n\n'
        'if __name__ == "__main__":\n    unittest.main()\n', encoding="utf-8")
    if not keep:
        shutil.copy(srcp, str(srcp) + ".monolith.bak")
        srcp.write_text('#!/usr/bin/env python3\n"""Launcher kept for compatibility: the code lives in the alf/ package."""\nfrom alf.cli import main\n\nif __name__ == "__main__":\n    main()\n', encoding="utf-8")
    print("modules:", ", ".join(mods)); print("import graph:", {m: sorted(v) for m, v in g.items()})
    print("OK: package written to alf/. run it with:  python3 -m alf   (or: pip install -e .  then:  alf)")

if __name__ == "__main__": main()