"""User tutorial scenes. Strings are typed into Alf (real output). Callables print with Alf's own UI
functions and show a realistic example exchange; they never open apps, record audio, use the camera,
call a model or touch the network."""
import contextlib
import io
import re
from types import SimpleNamespace

from rich.console import Console
from rich.text import Text

from alf import cognition

AGENT = SimpleNamespace(name="orchestrator")
WIDTH = 120
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _real(cmd, head=None):
    """Run a read-only slash command for real and show its output. Long output is cut to `head` lines and
    example email addresses inside Alf's own help text are replaced with a placeholder."""
    def step():
        import alf.cli  # noqa: F401  pylint: disable=unused-import   (installs the commands)
        from alf import session  # pylint: disable=import-outside-toplevel
        _prompt(cmd)
        inner = io.StringIO()
        term = Console(file=inner, force_terminal=True, color_system="truecolor", width=WIDTH)
        old = cognition.UI
        cognition.UI = term
        try:
            with contextlib.redirect_stdout(inner), contextlib.redirect_stderr(inner):
                session._command(cmd)  # pylint: disable=protected-access
        finally:
            cognition.UI = old
        lines = _EMAIL.sub("you@example.com", inner.getvalue().rstrip("\n")).splitlines()
        if head and len(lines) > head:
            lines = lines[:head] + [f"… ({len(lines) - head} more lines; type {cmd} to see all)"]
        cognition.UI.print(Text.from_ansi("\n".join(lines)))
    return step


def _prompt(text):
    cognition.UI.print(Text.assemble(("❯ ", "bold orange3"), (text, "bold")))


def _banner():
    cognition.ui_banner()


def _task_example():
    _prompt("create a README.md for this project")
    cognition.ui_ack()
    cognition.ui_turn_start()
    cognition.ui_tool("", AGENT, "list_dir", {"path": "."})
    cognition.ui_result("", "list_dir", "alf\nscripts\ntests\nREADME.md\npyproject.toml")
    cognition.ui_tool("", AGENT, "write_file", {"path": "README.md", "content": "# Alf\n…"})
    cognition.ui_result("", "write_file", "wrote README.md (42 lines)")
    cognition.ui_answer("✅ I wrote README.md: what the project does, how to install it and how to run it.\n"
                        "Files: README.md")
    _prompt("what does service.py do?")
    cognition.ui_turn_start()
    cognition.ui_tool("", AGENT, "explain_code", {"path": "alf/service.py"})
    cognition.ui_result("", "explain_code", "Always-on wake-word listener: waits for \"Alf\", then runs the request.")
    cognition.ui_answer("✅ service.py runs the always-on voice service. It listens silently, and when it hears "
                        "\"Alf\" or \"Alfi\" it sends the rest of the sentence to the orchestrator and speaks the answer.")


def _persian_example():
    _prompt("ساعت چنده؟")
    cognition.ui_turn_start()
    cognition.ui_answer("✅ الان ساعت ۱۴:۳۰ است.")
    _prompt("answer in English")
    cognition.ui_answer("✅ Okay, from now on I will answer in English.")
    _prompt("what time is it?")
    cognition.ui_turn_start()
    cognition.ui_answer("✅ It is 2:30 PM.")


def _browser_example():
    _prompt("open chrome")
    cognition.ui_answer("✅ Chrome is open.")
    _prompt("open LinkedIn in Safari")
    cognition.ui_turn_start()
    cognition.ui_tool("", AGENT, "open_browser", {"browser": "safari", "url": "https://www.linkedin.com"})
    cognition.ui_result("", "open_browser", "opened https://www.linkedin.com in Safari")
    cognition.ui_answer("✅ LinkedIn is open in Safari.")


def _queue_example():
    _prompt("create a Flask API in src/api")
    cognition.UI.print(Text("  ▶ started #1", style="green"))
    _prompt("write unit tests for the login module")
    cognition.UI.print(Text("  ⏸ queued #2 (position 1); it starts automatically when the current task finishes.",
                            style="yellow"))
    _prompt("+ also add a /health endpoint")
    cognition.UI.print(Text("  📎 attached to task #1; the orchestrator reads it before its next step", style="cyan"))


def _service_example():
    # Mirrors the lines alf/service.py prints when the always-on service starts, then one request.
    print("🟢 Alf always-on service started (wake words: alf, alfi | camera: on demand)")
    print("   Avoids microphone collisions with other apps automatically. Press Ctrl+C to stop.")
    print("   Languages: en, fa (rules.json voice_service.languages)")
    print("\n   How to talk to me — I stay silent until you call my name:\n"
          "     • \"Alf, open Chrome\"  ·  \"Alfi, what time is it in the US?\"  ·  \"الف، کروم رو باز کن\"\n"
          "     • just \"Alfi\" → I say \"Yes?\" and wait 10 s for your request\n"
          "     • I answer in the language you speak; \"Alf, speak Persian\" / \"Alf, answer in English\" switches\n"
          "     • \"Alf, stop service\" stops me  ·  speech without my name is ignored (logged in ~/.alf/voice.log)\n")
    print("🎙️  Listening for alf / alfi...")
    print("🎙️  [wake] open chrome")
    print("🔊 Got it. (voice received — working on your request)")
    cognition.UI.print(Text("✓ Chrome is open.", style="green"))


def _voice_example():
    _prompt("/voice")
    print("🎙️  Hi, I started listening.")
    print("✓ Finished listening.")
    print("🎙️  You said: \"what's on my calendar tomorrow?\"")
    cognition.ui_answer("✅ You have a dentist appointment at 10:00 and a team call at 16:00.")


def _camera_example():
    _prompt("/see what is on my desk?")
    print("📷 Camera active — I can see you.")
    print("📷 captured a frame")
    cognition.ui_turn_start()
    cognition.ui_answer("✅ Your desk has a laptop, a notebook and a cup of tea. The room is well lit.")


SCENES = [
    ("user-01-start", "Alf: first start", [
        _banner,
        _real("/help", head=24),
    ]),
    ("user-02-tasks", "Alf: type a task", [
        _task_example,
        _persian_example,
    ]),
    ("user-03-browser", "Alf: open apps and sites", [
        _browser_example,
        _real("/browser"),
    ]),
    ("user-04-code", "Alf: understand a project", [
        _real("/code", head=32),
    ]),
    ("user-05-parallel", "Alf: work on several things", [
        _queue_example,
        "/queue",
        "/tasks",
    ]),
    ("user-06-voice-service", "Alf: always-on voice", [
        _service_example,
    ]),
    ("user-07-voice-chat", "Alf: one voice conversation", [
        _voice_example,
    ]),
    ("user-08-camera", "Alf: look with the camera", [
        _camera_example,
    ]),
    ("user-09-memory", "Alf: memory", [
        "/memory",
    ]),
    ("user-10-skills", "Alf: skills", [
        "/skills",
    ]),
    ("user-11-tts", "Alf: natural voices", [
        "/tts",
        "/tts voices",
    ]),
    ("user-12-keys", "Alf: keys and commands", [
        "/keys",
    ]),
]
