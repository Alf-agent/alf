"""File-system and shell tools."""
import os
import re
import shutil
import subprocess
from . import core
from .agents import ORCH
from .cognition import _emit, _rtl_mode, _say, ui_banner, ui_input
from .core import CFG, ROOT, confirm, safe, tool

# ---------------------------------------------------------------- filesystem
@tool("Create or overwrite a text file with full content.", path=("string", "File path"), content=("string", "Full file content"))
def write_file(path, content):
    if not str(content).strip() and str(path).replace("\\", "/").rsplit("/", 1).pop() not in ("__init__.py", ".gitkeep", ".keep", "py.typed"):
        return "ERROR: content is empty. Write the real content of the file (an empty file is only allowed for __init__.py, .gitkeep, .keep and py.typed)."
    f = safe(path); f.parent.mkdir(parents=True, exist_ok=True); f.write_text(content, encoding="utf-8")
    return f"wrote {path} ({len(content)} chars)"


@tool("Read a text file.", path=("string", "File path"))
def read_file(path):
    return safe(path).read_text(encoding="utf-8", errors="replace")[:20000]


@tool("List files recursively under a directory ('.' for root).", path=("string", "Directory"))
def list_dir(path):
    b = safe(path)
    if not b.exists(): return "not found"
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv"}
    out = [str(p.relative_to(ROOT)) for p in sorted(b.rglob("*")) if not skip & set(p.parts)]
    return "\n".join(out)[:5000] or "(empty)"


@tool("Create a directory (with parents).", path=("string", "Directory path"))
def make_dir(path):
    safe(path).mkdir(parents=True, exist_ok=True); return f"created directory {path}"


@tool("Copy a file or directory.", src=("string", "Source"), dst=("string", "Destination"))
def copy_path(src, dst):
    s, d = safe(src), safe(dst)
    d.parent.mkdir(parents=True, exist_ok=True)
    # symlinks are copied as links, not followed: a link inside the folder must not pull in ~/.ssh or other outside files
    shutil.copytree(s, d, dirs_exist_ok=True, symlinks=True) if s.is_dir() else shutil.copy2(s, d, follow_symlinks=False)
    return f"copied {src} -> {dst}"


@tool("Move or rename a file or directory.", src=("string", "Source"), dst=("string", "Destination"))
def move_path(src, dst):
    d = safe(dst); d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(safe(src)), str(d)); return f"moved {src} -> {dst}"


@tool("Delete a file or directory (asks the user first).", path=("string", "Path to delete"))
def delete_path(path):
    p = safe(path)
    if p == ROOT: return "refusing to delete the workspace root"
    if not confirm(f"DELETE {path}"): return "denied by user"
    shutil.rmtree(p) if p.is_dir() else p.unlink()
    return f"deleted {path}"


@tool("Search text (regex) inside files under a directory.", pattern=("string", "Regex"), path=("string", "Directory", False))
def search_in_files(pattern, path="."):
    rx, hits = re.compile(pattern, re.I), []
    for f in safe(path).rglob("*"):
        if f.is_file() and not {".git", "node_modules", ".venv"} & set(f.parts):
            try:
                for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                    if rx.search(line): hits.append(f"{f.relative_to(ROOT)}:{i}: {line.strip()[:160]}")
            except Exception: pass
        if len(hits) >= 60: break
    return "\n".join(hits) or "no matches"


@tool("Run a shell command in the workspace (asks the user first).", command=("string", "Shell command"))
def run_command(command):
    if not confirm(f"$ {command}"): return "denied by user"
    try:
        r = subprocess.run(command, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=300)
        return f"exit={r.returncode}\nstdout:\n{r.stdout[-3000:]}\nstderr:\n{r.stderr[-3000:]}"
    except subprocess.TimeoutExpired:
        return "timeout after 300s"


@tool("Ask the human a question and return the answer.", question=("string", "Question"))
def ask_user(question):
    return input(f"      ❓ {question}\n      > ")


@tool("Ask the human a question and return the answer.", question=("string", "Question"))
def ask_user(question):
    for hook in list(core.ASK_HOOKS):          # in the voice service the question is asked out loud
        answer = hook(question)
        if answer is not None:
            return answer or "(the user gave no answer: continue without it if you can, otherwise finish and say what you need)"
    _emit(("? ", "bold yellow"), ("Question", "bold yellow")); _say(question, "", 2)
    return ui_input("  ❯ ")


def _ui_command(line):
    if line.startswith("/rtl"):
        arg = line[4:].strip()
        if arg in ("auto", "native", "shape", "off"): CFG["rtl"] = arg
        elif arg: print("usage: /rtl auto|native|shape|off"); return True
        _emit(("RTL mode: ", "bold"), (f"{CFG['rtl']} (in use: {_rtl_mode()})", ""))
        _say("نمونه: این یک متن فارسی است و شامل English و عدد ۱۲۳ هم می‌شود.", "", 2)
        _say("اگر این دو جمله از راست به چپ و درست خوانده می‌شوند، حالت فعلی مناسب است.", "", 2)
        return True
    if line == "/clear": os.system("clear"); ui_banner(); return True
    return False


ORCH.write_hint = "research/, notes/, docs/ or reports/. For every other file (README.md, .gitignore, source, config, tests) call delegate(agent='coder', ...) instead of writing it yourself"

ORCH.system += (" You cannot write project files yourself: delegate README.md, .gitignore, source, config and test files to coder, and documents, spreadsheets and charts to writer. "
                "Never ask the user which directory to use when delegation solves it.")
