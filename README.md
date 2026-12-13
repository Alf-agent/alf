# Alf

Alf is a local multi-agent assistant for the terminal. An orchestrator reads your request, plans it, and hands the work to specialist agents (coder, tester, reviewer, researcher, writer, designer, downloader) that use real tools: files, shell, web, documents, images, speech, video and animated scenes. It runs against [Ollama](https://ollama.com) or any OpenAI-compatible server, so your files and prompts stay on your machine.

## Features

- **Think, Act, Reflect** around every request: a short visible plan, tool use, then a self-check that can trigger one retry.
- **Memory**: working (current request), episodic (past requests and lessons), semantic (facts about you and your projects) and procedural (skills).
- **Skills**: reusable playbooks stored as `SKILL.md`. You can write them, or Alf can propose one after solving something new (always with your approval).
- **Guard rails**: file tools are confined to the workspace, shell commands and deletes ask first, dependency installs come from a fixed allow-list, memory refuses to store secrets.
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

Typical requests: "create a Flask API with tests", "research X and write a report in docs/", "make a sunset scene with a robot and put media/song.mp3 on it".

## Configuration

## Settings and models

Settings live in `~/.alf/settings.json` (global) and `<workspace>/.alf/settings.json` (this project; overrides global). Order of precedence: built-in defaults and environment variables, then global, then workspace, then a model chosen with `/model` in the session. Models, URLs and tokens are stored there; a token can be literal, `none`, or `env:VARIABLE_NAME`. Use `/model` to list and switch, `/model add` to register a model, and `/settings` to inspect or edit. Keep `.alf/` out of git if a workspace file holds a token.

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_BASE_URL` | `http://localhost:11434/v1` | OpenAI-compatible endpoint |
| `AGENT_MODEL` | `qwen3:8b` | model name (also `/model <name>`) |
| `IMAGE_BACKEND` | `a1111` | `a1111` (Stable Diffusion WebUI API, Draw Things) or `openai` |
| `IMAGE_URL` | `http://127.0.0.1:7860` | image server |
| `IMAGE_MODEL`, `IMAGE_API_KEY` | empty, `none` | model and key for the image server |
| `AGENT_MEMORY_DIR` | `~/.agent_memory` | where memory and skills live |
| `ALF_SPLASH`, `ALF_BOX` | `1` | set to `0` for a one-line header or the plain prompt |
| `NO_COLOR` | unset | disable colors |

## Commands

| Command | What it does |
|---|---|
| `<text>` | task for the orchestrator |
| `@coder <text>` (or any agent) | talk to one agent |
| `/tools`, `/doctor`, `/install [name]` | tools per agent, dependency check, install |
| `/memory`, `/memory add <fact>`, `/memory forget <id>`, `/memory clear <kind>` | inspect and edit memory |
| `/skills`, `/skill new\|add\|show\|delete\|on\|off` | manage skills |
| `/cog on\|off` | toggle think/act/reflect and memory |
| `/ws <path>`, `/model <name>`, `/yes`, `/speak`, `/listen [sec]` | workspace, model, auto-approve, speech |
| `/reset`, `/splash`, `/help`, `/exit` | reset the conversation, splash, help, quit |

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

## Project layout

| Module | Role |
|---|---|
| `alf/core.py` | config, client, workspace root, tool registry |
| `alf/fs.py`, `web.py`, `docs.py`, `media.py`, `scene.py`, `music.py` | tools |
| `alf/agents.py` | orchestrator and specialist agents |
| `alf/memory.py`, `reasoning.py`, `cognition.py` | memory, think/act/reflect, memory commands |
| `alf/runner.py` | tool-calling loop and delegation |
| `alf/deps.py`, `preflight.py` | dependencies and pre-flight checks |
| `alf/ui.py`, `cli.py` | splash, prompt, REPL, entry point |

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
- **Persian text looks reversed**: many terminals do not reorder right-to-left text. Try iTerm2 3.6 or newer, or WezTerm.
- **Model ignores tools**: use a model with tool calling and update Ollama; `/doctor` reports whether tool calling works.

## License

No license has been chosen yet. Add a `LICENSE` file and a `license` field in `pyproject.toml` before publishing.