"""Working directory for shell commands: run_command(cwd=...), a default folder per delegated task, and honest exit codes."""
import os
import re
import shlex
import threading
from pathlib import Path
from . import core
from .agents import ORCH
from .core import REG, as_list

def _infer(expected_files):
    """The folder that contains every expected file (inside the workspace, not the workspace root itself)."""
    try: paths = [core.safe(p) for p in as_list(expected_files)] if expected_files else []
    except Exception: return ""
    if not paths: return ""
    common = Path(os.path.commonpath([str(p) for p in paths]))
    if common.is_file(): common = common.parent
    return str(common) if common != core.ROOT and core.ROOT in common.parents and common.is_dir() else ""

_run = REG["run_command"]["fn"]
_TL = threading.local()   # the project folder and "last command failed" belong to ONE task: parallel tasks must not share them


def run_command(command, cwd=""):
    wd = cwd or getattr(_TL, "workdir", "") or ""
    if wd:
        try: folder = core.safe(wd)
        except Exception as e: return f"ERROR: cwd {wd!r} is outside the workspace ({e})"
        if not folder.is_dir(): return f"ERROR: cwd {wd!r} is not a directory"
        command = f"cd {shlex.quote(str(folder))} && {command}"
    out = str(_run(command))
    m = re.match(r"exit=(-?\d+)", out)
    code = int(m.group(1)) if m else 0
    _TL.failed = code >= 2 or out.startswith(("ERROR", "timeout", "denied"))
    return ("ERROR: the command failed. " + out) if code != 0 else out
REG["run_command"]["fn"] = run_command
REG["run_command"]["params"] = {**REG["run_command"]["params"], "cwd": ("string", "Folder to run in (inside the workspace). Default: the project folder of the current task, else the workspace root", "opt")}

def _anchor(files, folder):
    """Relative deliverables of a task with a project folder live inside that folder."""
    return [str(Path(f).expanduser()) if Path(f).expanduser().is_absolute() else str(Path(folder) / f) for f in as_list(files)] if files else files

_delegate = REG["delegate"]["fn"]
def delegate(agent, task, expected_files=None, workdir=""):
    previous = getattr(_TL, "workdir", ""); _TL.workdir = workdir or _infer(expected_files) or previous; _TL.failed = False
    try:
        if workdir:
            try:
                folder = core.safe(workdir)
                expected_files = _anchor(expected_files, folder)
                task += (f"\n\n[PROJECT FOLDER] {folder}\nCreate and edit every file of this task inside this folder, using absolute paths such as {folder}/index.html. "
                         "Ignore any other project folder that appears in your memory context.")
            except Exception: pass
        out = _delegate(agent, task, expected_files)
    finally: _TL.workdir = previous
    if getattr(_TL, "failed", False) and not str(out).startswith(("FAILED", "MISSING_DEPENDENCY")):
        return "FAILED: the last shell command of this task failed, so the task is not complete. " + str(out)[:400]
    return out

REG["delegate"]["fn"] = delegate
REG["delegate"]["params"] = {**REG["delegate"]["params"], "workdir": ("string", "Project folder (inside the workspace) where shell commands of this task run, for example git commands. Defaults to the folder that contains expected_files", "opt")}

ORCH.system += (" Shell commands run in the workspace root unless a project folder is given: when a task works inside a project folder, pass workdir (and list the files in expected_files) "
                "and always state the folder in the task text, also for follow-up steps such as git add and git commit.")
