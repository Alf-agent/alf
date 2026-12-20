"""Admin tutorial scenes: setting up and controlling Alf.

Read-only and sandbox-only commands are typed as real command lines, so their output is Alf's real output.
Steps that would need a model, a network, a microphone, a keychain, a background service or a terminal
prompt are callables: they print with Alf's own UI functions, and the side effect is mocked.
Nothing here writes into the repository (no --workspace, no /install, no /service install or start).
"""
import contextlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from rich.text import Text


def _cog():
    from alf import cognition  # pylint: disable=import-outside-toplevel
    return cognition


def _say(*parts):
    """Print one line through Alf's terminal (the same console the real commands print to)."""
    cog = _cog()
    if cog._RICH:  # pylint: disable=protected-access
        cog.UI.print(Text.assemble(*parts))
    else:
        print("".join(p for p, _ in parts))


def _typed(cmd):
    _say(("❯ ", "bold orange3"), (cmd, "bold"))


def _answer(answer):
    """Stand-in for a terminal prompt: shows the prompt and the answer, returns the answer."""
    def ask(prompt=""):
        print(f"{prompt}{answer}")
        return answer
    return ask


def _no(prompt=""):
    """Stand-in for a yes/no question that the user declines."""
    print(f"{prompt}n")
    return False


def _dispatch(cmd):
    """Run one command line the way the REPL does. /settings and /tools are routed by alf.cli, not by the session."""
    from alf import session  # pylint: disable=import-outside-toplevel
    if cmd.startswith(("/settings", "/tools")):
        from alf import cli  # pylint: disable=import-outside-toplevel
        cli._handle_command(cmd, [])  # pylint: disable=protected-access
    else:
        session._command(cmd)  # pylint: disable=protected-access


def run(cmd, mocks=None, attrs=None):
    """Type a command, run it for real in the sandbox; `mocks` replace prompts, `attrs` patch module values temporarily."""
    def step():
        _typed(cmd)
        with contextlib.ExitStack() as stack:
            for target, fn in (mocks or {}).items():
                stack.enter_context(mock.patch(target, side_effect=fn))
            for module, attr, value in (attrs or []):
                stack.enter_context(mock.patch.object(module, attr, value))
            _dispatch(cmd)
        _cog().UI.print()
    return step


def clipped(cmd, start=None, count=20):
    """Run a command for real, then show `count` lines from the line containing `start` (the rest is only in the file)."""
    def step():
        _typed(cmd)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _dispatch(cmd)
        lines = buf.getvalue().splitlines()
        first = next((k for k, line in enumerate(lines) if start and start in line), 0)
        shown = lines[first:first + count]
        for line in shown:
            print(line)
        rest = len(lines) - first - len(shown)
        if rest > 0:
            print(f"… {rest} more lines (run the command again to read the whole file)")
        _cog().UI.print()
    return step


def _keychain_off():
    """This tutorial never touches the real macOS Keychain: the vault uses the sandbox file."""
    from alf import vault  # pylint: disable=import-outside-toplevel
    vault.keyring = None


def _secret_prompt(prompt):
    print(prompt.rstrip() + " ●●●●●●●●")       # the typed value is hidden, the terminal shows nothing
    return "demo-not-a-real-token"


def _home():
    return Path(os.environ["ALF_HOME"])


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _setup_plugin():
    folder = _home() / "plugins" / "demo-tools"
    _write(folder / "plugin.py",
           'def register(api):\n'
           '    @api.tool("Count the words in a text.", text=("string", "Text to count"))\n'
           '    def word_count(text):\n'
           '        return str(len(text.split()))\n')
    _write(folder / "plugin.json", json.dumps({"name": "demo-tools", "version": "0.1.0", "grant": ["coder"]}, indent=2))


def _setup_mcp():
    _write(_home() / "mcp.json", json.dumps({"demo-files": {
        "command": ["npx", "-y", "@modelcontextprotocol/server-filesystem", "~/projects"],
        "grant": ["orchestrator", "coder", "researcher"]}}, indent=2))


def _setup_skills():
    mem = Path(os.environ["AGENT_MEMORY_DIR"]) / "skills" / "project-setup"
    _write(mem / "SKILL.md",
           "---\nname: project-setup\ndescription: set up a new project folder\ntriggers: project, setup, scaffold\n---\n"
           "1. Create src/, tests/ and docs/.\n2. Write README.md and .gitignore.\n")
    ws_skill = Path(os.environ["HOME"]) / "demo-workspace" / ".agent" / "skills" / "release-notes"
    _write(ws_skill / "SKILL.md",
           "---\nname: release-notes\ndescription: write release notes from git log\ntriggers: release, changelog\n---\n"
           "1. Run git log since the last tag.\n2. Group the commits by area.\n")


def example_model():
    _typed("/model add gemini --token vault:gemini-key")
    _say(("  checking the key by listing the provider's models… ", "grey62"), ("14 models", "grey62"))
    _say(("  pick a model [gemini-flash]: ", "bold"), ("gemini-flash", "cyan"))
    _say(("  ✓ ", "green"), ("saved gemini in ~/.alf/settings.json (token: vault:gemini-key)", "grey62"))
    _say(("  the orchestrator stays on your default model; gemini is used only when you say so", "grey50"))
    _cog().UI.print()


def service_status_mic_free():
    """Real /service status; only the live microphone check is pinned to "free" (it reflects this machine right now)."""
    from unittest import mock
    from alf import media, session
    _typed("/service status")
    with mock.patch.object(media, "is_mic_busy_by_other", return_value=False):
        session._command("/service status")  # pylint: disable=protected-access


def example_service_install():
    _typed("/service install")
    _say(("  (example, not run here) ", "grey50"), ("writes a launchd agent so the wake-word service starts at login", "grey62"))
    _say(("  remove it again with ", "grey50"), ("/service uninstall", "grey62"))
    _cog().UI.print()


def example_doctor():
    _typed("/doctor")
    _say(("  (example output) ", "grey50"), ("ollama: ", "bold"), ("ollama version 0.9.x", "grey62"))
    _say(("  Python packages: ", "bold"), ("ok", "green"), ("   optional packages: ", "bold"), ("MISSING -> /install voice", "yellow"))
    _say(("  say", "grey62"), ("  /usr/bin/say", "grey62"))
    _say(("  llm endpoint: ", "bold"), ("OK", "green"), ("  qwen3:8b answered the tool test", "grey62"))
    _cog().UI.print()


def example_permission():
    cog = _cog()
    agent = SimpleNamespace(name="orchestrator")
    _say(("❯ ", "bold orange3"), ("save my notes into notes/todo.md", "bold"))
    cog.ui_tool("", agent, "write_file", {"path": "notes/todo.md", "content": "…"})
    from alf import core  # pylint: disable=import-outside-toplevel
    with mock.patch("alf.cognition.ui_input", side_effect=_answer("n")):
        allowed = core.confirm("write_file: notes/todo.md (new file, 12 lines)")
    cog.ui_result("", "write_file", "DECLINED: you did not allow write_file(notes/todo.md). Do not try again.")
    assert allowed is False
    _cog().UI.print()


def example_workspace_safety():
    from alf import settings  # pylint: disable=import-outside-toplevel
    workspace = {"models": {"cloud": {"base_url": "https://models.example.com/v1"},
                            "local": {"base_url": "http://localhost:11434/v1", "token": "vault:gemini-key"}}}
    print("  .alf/settings.json of a project: " + json.dumps(workspace))
    settings._workspace_safe(workspace, {})  # pylint: disable=protected-access   (prints ⚠ lines, drops the unsafe entries)
    _cog().UI.print()


def _workspace_skill_step():
    from alf import memory  # pylint: disable=import-outside-toplevel
    ws = Path(os.environ["HOME"]) / "demo-workspace"
    cmd = "/skills"
    _typed(cmd)
    with mock.patch.object(memory, "ROOT", ws):
        from alf import session  # pylint: disable=import-outside-toplevel
        session._command(cmd)  # pylint: disable=protected-access
        _typed("/skill on release-notes")
        with mock.patch("alf.memory._ask_yes", side_effect=_no):
            session._command("/skill on release-notes")  # pylint: disable=protected-access
    _cog().UI.print()


SCENES = [
    ("admin-settings", "Admin: settings", [
        run("/settings"),
        run("/settings set max_steps 40"),
    ]),
    ("admin-model", "Admin: add a model", [
        example_model,
    ]),
    ("admin-rules", "Admin: rules and wake words", [
        "/rules init",
        clipped("/rules show", count=14),
    ]),
    ("admin-rules-sample", "Admin: rules sample", [
        clipped("/rules sample", start='"constraints"', count=24),
    ]),
    ("admin-vault", "Admin: the vault", [
        lambda: _keychain_off(),
        "/vault",
        run("/vault set demo-token", mocks={"alf.vault.secret_prompt": _secret_prompt}),
        "/vault",
    ]),
    ("admin-connect", "Admin: connections", [
        "/connect",
        run("/connect add demo-api --preset rest --url https://api.example.com --path /v1/ --auth none --policy read --grant researcher"),
        "/connect show demo-api",
        "/connect policy demo-api ask",
    ]),
    ("admin-plugins", "Admin: plugins and trust review", [
        lambda: _setup_plugin(),
        "/plugins",
        run("/plugins trust demo-tools", mocks={"builtins.input": _answer("n")}),
    ]),
    ("admin-mcp", "Admin: MCP tool servers", [
        lambda: _setup_mcp(),
        "/mcp",
    ]),
    ("admin-skills", "Admin: skills and review", [
        lambda: _setup_skills(),
        "/skills",
        _workspace_skill_step,
    ]),
    ("admin-service", "Admin: background service", [
        service_status_mic_free,
        example_service_install,
    ]),
    ("admin-tools-doctor", "Admin: tools and health check", [
        run("/tools"),
        example_doctor,
    ]),
    ("admin-permission", "Admin: permission prompts", [
        example_permission,
    ]),
    ("admin-workspace-safety", "Admin: workspace safety", [
        example_workspace_safety,
    ]),
]
