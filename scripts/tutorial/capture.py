"""Capture real Alf terminal screens as SVG "screenshots" for the tutorial.

Runs in a throwaway home folder: your real ~/.alf, vault, memory and settings are never read or changed,
so no personal data or secrets can end up in a screenshot. Nothing is sent anywhere.

    ~/.agent-venv/bin/python scripts/tutorial/capture.py scenes_user              # every scene in scenes_user.py
    ~/.agent-venv/bin/python scripts/tutorial/capture.py scenes_admin admin-rules # one scene

A scene is a list of steps. A step is either a command line typed into Alf ("/rules show", "/help"),
or a callable that prints with Alf's own UI functions (for screens that need a model, a microphone or a browser:
those side effects are replaced, the rendering is Alf's real one).
"""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_REAL_HOME = str(Path.home())
OUT = REPO / "docs" / "tutorial" / "shots"
_SANDBOX = Path(tempfile.mkdtemp(prefix="alf_tutorial_home_"))
for var, sub in (("HOME", ""), ("ALF_HOME", ".alf"), ("AGENT_MEMORY_DIR", ".agent_memory")):
    os.environ[var] = str(_SANDBOX / sub) if sub else str(_SANDBOX)
(_SANDBOX / ".alf").mkdir(parents=True, exist_ok=True)
os.environ.setdefault("OPENAI_BASE_URL", "http://localhost:11434/v1")
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from rich.console import Console  # noqa: E402  (after the sandbox env is set)
from rich.text import Text  # noqa: E402

WIDTH = 120


def _alf():
    import alf.cli  # noqa: F401  pylint: disable=import-outside-toplevel,unused-import   (installs commands and the session layer)
    from alf import session  # pylint: disable=import-outside-toplevel
    return session


def render(steps, prompt="❯ "):
    """Run the steps and return everything Alf printed, as ANSI text."""
    buf = io.StringIO()
    term = Console(file=buf, force_terminal=True, color_system="truecolor", width=WIDTH)
    from alf import cognition  # pylint: disable=import-outside-toplevel
    session = _alf()
    old_ui = cognition.UI
    cognition.UI = term
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            for step in steps:
                if callable(step):
                    step()
                    continue
                term.print(Text.assemble((prompt, "bold orange3"), (step, "bold")))
                session._command(step)  # pylint: disable=protected-access
                term.print()
    finally:
        cognition.UI = old_ui
    return buf.getvalue()


def shot(name, title, steps):
    """Render one scene to docs/tutorial/shots/<name>.svg and return its path."""
    ansi = render(steps)
    for private, shown in ((str(REPO), "~/projects/alf"), (str(_SANDBOX), "~"), (_REAL_HOME, "~"), (os.getenv("USER", "") or "\0", "you")):
        ansi = ansi.replace(private, shown)      # no real paths or user name in a screenshot
    rec = Console(record=True, width=WIDTH, file=io.StringIO(), force_terminal=True, color_system="truecolor")
    rec.print(Text.from_ansi(ansi.rstrip() + "\n"))
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}.svg"
    (OUT / f"{name}.txt").write_text(rec.export_text(clear=False), encoding="utf-8")   # plain text, to check what the screen says
    path.write_text(rec.export_svg(title=title), encoding="utf-8")
    return path


def run(scenes, only=None):
    done = []
    for name, title, steps in scenes:
        if only and name not in only: continue
        done.append(str(shot(name, title, steps).relative_to(REPO)))
    print(json.dumps(done, indent=1), file=sys.__stdout__)


if __name__ == "__main__":
    import importlib  # pylint: disable=wrong-import-position
    sys.path.insert(0, str(Path(__file__).parent))
    mod = importlib.import_module(sys.argv[1] if len(sys.argv) > 1 else "scenes_user")
    run(mod.SCENES, set(sys.argv[2:]) or None)
