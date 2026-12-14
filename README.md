# Alf

Alf is a local multi-agent assistant for the terminal. An orchestrator reads your request, plans it, and hands the work to specialist agents (coder, tester, reviewer, researcher, writer, designer, downloader) that use real tools: files, shell, web, documents, images, speech, video and animated scenes. It runs against [Ollama](https://ollama.com) or any OpenAI-compatible server, so your files and prompts stay on your machine unless you choose a cloud model.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Install](#install)
- [Quick start](#quick-start)
- [Working while a task runs](#working-while-a-task-runs)
- [Using other models (Gemini and more)](#using-other-models-gemini-and-more)
- [Plugins and MCP tools](#plugins-and-mcp-tools)
- [Working in a project folder and Git](#working-in-a-project-folder-and-git)
- [Configuration](#configuration)
- [Commands and keys](#commands-and-keys)
- [Skills](#skills)
- [Where Alf stores things](#where-alf-stores-things)
- [Project layout](#project-layout)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [License](#license)

## Features

- **Think, Act, Reflect** around every request: a short visible plan, tool use, then a self-check that can trigger one retry.
- **Several prompts at once**: keep typing while a task runs. Prompts are queued, or attached to the running task.
- **Other models as sub-agents**: say "use gemini to ..." and Alf delegates that work to the model, while the orchestrator stays in control.
- **Plugins and MCP**: add your own tools with a small Python file, a pip package, or any MCP tool server.
- **Memory**: working (current request), episodic (past requests and lessons), semantic (facts about you and your projects) and procedural (skills).
- **Skills**: reusable playbooks stored as `SKILL.md`. You can write them, or Alf can propose one after solving something new (always with your approval).
- **Guard rails**: file tools are confined to the workspace, shell commands and deletes ask first, dependency installs come from a fixed allow-list, memory refuses to store secrets, plugins must be trusted before they run.
- **Media**: images (Stable Diffusion API compatible), text-to-speech, speech-to-text, narrated videos, procedural animated scenes (GIF/MP4) and background music.
- **Documents**: Markdown, HTML, DOCX, PDF, spreadsheets, slides and charts; plain-text and config files such as `.gitignore` are written exactly as given.

## Requirements

- Python 3.10 or newer
- A model server with tool calling, for example Ollama (`ollama pull qwen3:8b`)
- Optional system tools: `ffmpeg` (video, audio, music), `git`; macOS `say` or `piper` for speech

## Install

```bash
python3 -m venv ~/.agent-venv && source ~/.agent-venv/bin/activate
pip install -e ".[all]"          # from a clone of this repository
alf --help
```

Extras: `docs` (DOCX, XLSX, PPTX, PDF, charts), `web` (search, page parsing), `media` (Pillow), `stt` (faster-whisper), `stt-mlx` (mlx-whisper, Apple Silicon), `all`, `dev` (build and release tools). Inside Alf, `/doctor` shows what is missing and `/install` installs it after asking.

## Quick start

```bash
alf -w ~/projects/my-app                     # interactive, workspace = that folder
alf -w ~/projects/my-app "add a README and a .gitignore"    # one-shot
python3 -m alf                               # same thing without the console command
```

Typical requests:

- "create a Flask API with tests"
- "research X and write a report in docs/"
- "make a sunset scene with a robot and put media/song.mp3 on it"
- "use gemini to refactor src/utils.py"

## Working while a task runs

You do not have to wait for a task to finish. The prompt stays open while Alf works.

| You do this | What happens |
|---|---|
| Type a new request and press **Enter** | It is **queued**. It starts automatically when the current task is finished. |
| Press **Ctrl+J**, or start the line with `+ ` | The text is **attached to the running task**. The orchestrator reads it before its next step and adjusts its plan. |
| `/queue` | Shows the running task and the queue. |
| `/cancel` or **Ctrl+C** | Stops the running task at its next step. |
| `/cancel <n>` or `/cancel all` | Removes queued task `n`, or everything. |
| **Ctrl+C** again when nothing is running | Quits Alf. |

Examples:

```text
❯ create a Flask API in src/api
  ▶ started #1
❯ write unit tests for the login module
  ⏸ queued #2 (position 1); it starts automatically when the current task finishes.
❯ + also add a /health endpoint
  📎 attached to task #1; the orchestrator reads it before its next step
```

Good to know:

- **Ctrl+Enter**: most terminals send the same key for Enter and Ctrl+Enter, so Alf cannot tell them apart by itself. Use **Ctrl+J** or `+ `. If your terminal can send the sequence `ESC [ 13 ; 5 u` (or `ESC [ 27 ; 5 ; 13 ~`) for Ctrl+Enter, Alf treats it as Ctrl+J.
- **Esc, then Enter** still inserts a new line in your prompt.
- Tasks run **one after another**, not in parallel.
- An attached note is read by the orchestrator. A sub-agent that is already in the middle of its work will not see it; the orchestrator passes it on at its next step. If the task has already finished, the note simply runs as the next task.
- Questions and approvals from a running task (`allow? [y/N]`, or a question to you) appear above the prompt. Type the answer at the prompt and press Enter.
- `/reset` and `/ws` are refused while tasks are running or queued. Use `/cancel all` first.
- While the prompt is open, the "thinking" spinner is turned off.

## Using other models (Gemini and more)

Name a model or provider in your request, and Alf uses it as a **sub-agent**:

```text
use gemini to create a REST API in src/api
@gemini add type hints to utils.py
با gemini یک اسکریپت بنویس
```

How it works:

1. Alf looks for the name in your models (`/model`) and on your model server.
2. If the model is not set up yet, Alf tells you and asks for an API key or token (input is hidden). It checks the key by listing the provider's models, lets you pick one (the newest Flash model is the default for Gemini), and saves it in `~/.alf/settings.json` (file mode 600). If `GEMINI_API_KEY` is set in your environment, Alf offers to use it and stores only `env:GEMINI_API_KEY`.
3. The model becomes an extra agent with the coding, research and writing tools. The **orchestrator keeps running on your default model**, hands the job to that agent, checks the result and talks to you. The sub-agent never asks you anything directly.

Built-in providers (OpenAI-compatible endpoints): `gemini` (`https://generativelanguage.googleapis.com/v1beta/openai/`), `openai`, `openrouter`. For any other provider, register it yourself:

```text
/model add my-model --url [https://api.example.com/v1](https://api.example.com/v1) --token env:MY_API_KEY
use my-model to summarize docs/notes.md
```

Notes:

- The model that runs the orchestrator itself is ignored when you mention it.
- A mention only counts after words like `use`, `using`, `with`, `via`, `ask` (or `با` / `از` / `توسط`), after `@`, or at the start of a line followed by a comma. "create a gemini constellation script" does not switch models.
- Keep tokens out of git. Use `env:VARIABLE_NAME` for workspace settings.
- Cloud models receive the prompts and file contents that Alf sends them. Use them only for work you are comfortable sharing.

## Plugins and MCP tools

You can add tools to Alf in three ways.

### 1. A plugin folder

Create a plugin from a template:

```text
/plugins new word-tools
```

This creates `~/.alf/plugins/word-tools/` with two files. Edit `plugin.py`:

```python
from alf.core import tool

@tool("Count the words in a text.", text=("string", "Text to count"))
def word_count(text):
    return str(len(text.split()))
```

A parameter is `name=("type", "description")`. Add a third element, for example `False`, to make it optional. Types are `string`, `integer`, `number`, `boolean` and `array`.

`plugin.json` says which agents may use the tools:

```json
{
  "name": "word-tools",
  "version": "0.1.0",
  "description": "Small text helpers",
  "grant": ["coder"]
}
```

`grant` can list `coder`, `tester`, `reviewer`, `researcher`, `writer`, `designer`, `downloader` or `orchestrator`. The default is `["coder"]`.

For more control, add a `register(api)` function:

```python
def register(api):
    @api.tool("Shout a text.", text=("string", "Text"))
    def shout(text):
        return text.upper()

    @api.command("hello")                 # adds the slash command /hello
    def hello(arg):
        return "hello " + arg

    api.add_agent("poet", "You write short poems.", ["write_file"])
    api.grant("researcher", "shout")
```

Plugins are found in `~/.alf/plugins/<name>/` (all projects) and `<workspace>/.alf/plugins/<name>/` (this project).

**Trust.** Plugin code runs with your permissions, so Alf does not load a plugin until you approve it. Alf stores a hash of the files and asks again whenever the code changes:

```text
/plugins                 list plugins and the ones waiting for approval
/plugins trust <name>    show the code, then ask whether to load it
/plugins reload          load plugins again after editing them
```

Plugins created with `/plugins new` are trusted automatically because you are the author.

### 2. A pip package

A package can register itself in the entry-point group `alf.plugins`. The entry point is a function that takes `api` (the same object as above). Packages you install with pip are loaded automatically and their tools go to the `coder` agent.

```toml
[project.entry-points."alf.plugins"]
my_tools = "my_package.alf_plugin:register"
```

### 3. An MCP server

Alf can use tools from any [Model Context Protocol](https://modelcontextprotocol.io) server that speaks over standard input/output:

```text
/mcp add files npx -y @modelcontextprotocol/server-filesystem /Users/you/projects
/mcp                      list servers
/mcp remove files
```

- Use absolute paths in the command; `~` is not expanded.
- Each tool appears as `mcp_<server>_<tool>` and is given to the `coder` and `researcher` agents.
- Tools that the server marks as read-only run without asking. For all others Alf asks first, like it does for shell commands.
- Output from MCP tools is marked as untrusted data.
- Servers are saved in `~/.alf/mcp.json` and started again when Alf starts. Their logs are in `~/.alf/mcp-<name>.log`.

## Working in a project folder and Git

Shell commands run in the **project folder of the task**: Alf takes the folder that contains the task's expected files. You can see it in the approval box, for example `$ cd '/Users/you/proj' && git add .`.

- A command that fails with exit code 2 or higher makes the delegated task report `FAILED`, even if the expected files exist. Alf then retries or tells you what went wrong.
- Empty files are not accepted as finished work. A README, `.gitignore` or source file must have real content.
- If the same failing call is repeated three times, Alf stops that task instead of looping.
- To keep everything inside one project, start Alf with `alf -w <project folder>`.

## Configuration

Settings live in `~/.alf/settings.json` (global) and `<workspace>/.alf/settings.json` (this project; overrides global). Order of precedence: built-in defaults and environment variables, then global, then workspace, then a model chosen with `/model` in the session. Models, URLs and tokens are stored there; a token can be literal, `none`, or `env:VARIABLE_NAME`. Use `/model` to list and switch, `/model add` to register a model, and `/settings` to inspect or edit. Keep `.alf/` out of git if a workspace file holds a token.

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_BASE_URL` | `http://localhost:11434/v1` | OpenAI-compatible endpoint |
| `AGENT_MODEL` | `qwen3:8b` | model name (also `/model <name>`) |
| `IMAGE_BACKEND` | `a1111` | `a1111` (Stable Diffusion WebUI API, Draw Things) or `openai` |
| `IMAGE_URL` | `http://127.0.0.1:7860` | image server |
| `IMAGE_MODEL`, `IMAGE_API_KEY` | empty, `none` | model and key for the image server |
| `AGENT_MEMORY_DIR` | `~/.agent_memory` | where memory and skills live |
| `ALF_HOME` | `~/.alf` | settings, plugins, MCP configuration |
| `ALF_SPLASH`, `ALF_BOX` | `1` | set to `0` for a one-line header or the plain prompt |
| `NO_COLOR` | unset | disable colors |

The image server is only checked when your request asks Alf to **create** an image (for example "generate a logo"). A request that merely fetches or processes images with a script does not need it.

## Commands and keys

| Command | What it does |
|---|---|
| `<text>` | task for the orchestrator (queued if another task is running) |
| `@coder <text>` (or any agent, or a model such as `@gemini`) | talk to one agent |
| `use <model> to ...` | do the work with that model as a sub-agent |
| `/queue`, `/cancel [n\|all]`, `/attach <text>` | see the queue, stop or remove tasks, attach a note to the running task |
| `/model`, `/model <name>`, `/model add\|token\|default\|remove` | list, switch and manage models and tokens |
| `/settings`, `/settings set <key> <value> [--workspace]` | show and edit settings |
| `/plugins`, `/plugins new\|trust\|reload` | manage plugins |
| `/mcp`, `/mcp add\|remove` | manage MCP tool servers |
| `/tools`, `/doctor`, `/install [name]` | tools per agent, dependency check, install |
| `/memory`, `/memory add <fact>`, `/memory forget <id>`, `/memory clear <kind>` | inspect and edit memory |
| `/skills`, `/skill new\|add\|show\|delete\|on\|off` | manage skills |
| `/cog on\|off` | toggle think/act/reflect and memory |
| `/ws <path>`, `/yes`, `/speak`, `/listen [sec]` | workspace, auto-approve, speech |
| `/rtl auto\|native\|shape\|off`, `/clear` | Persian/Arabic display mode, clear the screen |
| `/reset`, `/splash`, `/help`, `/exit` | reset the conversation, splash, help, quit |

| Key | What it does |
|---|---|
| **Enter** | send the prompt (queue it if a task is running) |
| **Esc**, then **Enter** | new line inside the prompt |
| **Ctrl+J** | send the prompt as a note for the running task |
| **Ctrl+C** | stop the running task; press again when idle to quit |

## Skills

A skill is a folder with a `SKILL.md` in `~/.agent_memory/skills/<name>/` (global) or `<workspace>/.agent/skills/<name>/` (per project):

```markdown
***
name: project-setup
description: set up a new project folder
triggers: project, setup, scaffold
***
1. Create src/, tests/ and docs/.
2. Write README.md and .gitignore.
3. Ask the coder to run git init.
```

Matching skills are added to the request automatically. Skills contain instructions only, never code that runs by itself.

## Where Alf stores things

| Path | Content |
|---|---|
| `~/.alf/settings.json` | global settings, models and tokens (mode 600) |
| `<workspace>/.alf/settings.json` | project settings (overrides global) |
| `~/.alf/plugins/<name>/` | your plugins |
| `<workspace>/.alf/plugins/<name>/` | project plugins |
| `~/.alf/plugins.trust.json` | hashes of the plugins you approved |
| `~/.alf/mcp.json`, `~/.alf/mcp-<name>.log` | MCP servers and their logs |
| `~/.agent_memory/` | memory and skills |
| `~/.agent_history_pt` | prompt history |

## Project layout

| Module | Role |
|---|---|
| `alf/core.py` | config, client, workspace root, tool registry |
| `alf/settings.py` | settings files, models and tokens, `/model` and `/settings` |
| `alf/fs.py`, `web.py`, `docs.py`, `media.py`, `scene.py`, `music.py` | tools |
| `alf/agents.py` | orchestrator and specialist agents |
| `alf/memory.py`, `reasoning.py`, `cognition.py` | memory, think/act/reflect, memory commands, terminal UI |
| `alf/runner.py` | tool-calling loop and delegation |
| `alf/workdir.py` | project folder for shell commands, honest exit codes |
| `alf/session.py` | prompt queue, attach, cancel, questions from running tasks |
| `alf/models.py` | other models as sub-agents |
| `alf/plugins.py` | plugins, pip entry points, MCP client |
| `alf/deps.py`, `preflight.py` | dependencies and pre-flight checks |
| `alf/ui.py`, `cli.py` | splash, REPL, entry point |

## Development

```bash
pip install -e ".[all,dev]"
python -m unittest discover -s tests -t . -v
python -m build && python -m twine check dist/*
```

CI runs the tests on Linux and macOS for Python 3.10 to 3.13. Releases are described in [RELEASING.md](RELEASING.md); changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Troubleshooting

- **`alf: command not found`**: activate the virtual environment, or run `python3 -m alf`.
- **`MISSING_DEPENDENCY`**: run `/doctor`, then `/install <name>`.
- **Image request fails with HTTP 422 and `"model": null`**: open the image app (for example Draw Things) and select or download a model first.
- **Persian text looks reversed**: many terminals do not reorder right-to-left text. Try iTerm2 3.6 or newer, or WezTerm, or `/rtl shape`.
- **Model ignores tools**: use a model with tool calling and update Ollama; `/doctor` reports whether tool calling works.
- **`⚠ session: concurrent prompts are disabled`**: `alf/cli.py` has a different prompt function than Alf expects. Update Alf or report the message with your `cli.py`.
- **A new prompt does nothing while a task runs**: check `/queue`. Prompts are queued; use Ctrl+J or `+ ` to attach one to the running task.
- **Ctrl+Enter acts like Enter**: use Ctrl+J, or map Ctrl+Enter in your terminal to send a line feed.
- **A plugin shows "not trusted yet"**: review it with `/plugins trust <name>`. The message also appears after you change a plugin's code.
- **`use gemini ...` asks for a key every time**: the key could not be saved. Check that `~/.alf/settings.json` is writable, or set `GEMINI_API_KEY`.
- **An MCP server does not start**: run its command in a normal terminal first and check `~/.alf/mcp-<name>.log`.

## License

Copyright (c) 2026 Amirhossein Ashouripourkoupass. All rights reserved. See [LICENSE.md](LICENSE.md).