# Alf

Alf is a local multi-agent assistant for the terminal. An orchestrator reads your request, plans it, and hands the work to specialist agents (coder, tester, reviewer, researcher, writer, designer, downloader) that use real tools: files, shell, web, documents, images, live camera vision, voice conversation, speech, video and animated scenes. It can also work with your own services (Figma, IMAP/SMTP email servers, n8n, Gmail, Google Drive, Google Calendar, GitHub, Slack, Notion, Linear, Jira, websites, any REST API) through connections whose passwords and tokens the model never sees. It runs against [Ollama](https://ollama.com) or any OpenAI-compatible server, so your files and prompts stay on your machine unless you choose a cloud model.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Install](#install)
- [Quick start](#quick-start)
- [How to talk to Alf](#how-to-talk-to-alf)
- [Voice and camera](#voice-and-camera)
- [Working while a task runs](#working-while-a-task-runs)
- [Writing multi-line prompts](#writing-multi-line-prompts)
- [Using other models (Gemini and more)](#using-other-models-gemini-and-more)
- [Plugins and MCP tools](#plugins-and-mcp-tools)
- [Connecting external services](#connecting-external-services)
- [Your social accounts](#your-social-accounts-facebook-instagram-linkedin-tiktok)
- [Working in a project folder and Git](#working-in-a-project-folder-and-git)
- [Memory](#memory)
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
- **Multi-line prompts**: Shift+Enter (after a one-time terminal setup), Esc then Enter, or just paste several lines.
- **Other models as sub-agents**: say "use gemini to ..." and Alf delegates that work to the model, while the orchestrator stays in control.
- **Plugins and MCP**: add your own tools with a small Python file, a pip package, or any MCP tool server.
- **External services**: connect Figma, IMAP/SMTP email servers, Gmail, Google Drive, Google Calendar, GitHub, Slack, Notion, Linear, Jira, n8n, websites and REST APIs with `/connect` (or ask the orchestrator to set one up via `setup_connection`). Credentials live in a vault and are added by Alf, never by the model.
- **Voice and camera**: talk hands-free with `/voice` (with spoken start/finish/response confirmations and acoustic tone cues), inspect your webcam with `/camera` (or `/voice --cam`) using local Ollama or cloud vision models with expression/emotion awareness, and toggle spoken replies with `/speak`.
- **Memory**: working (current request), episodic (past requests and lessons), semantic (facts about you and your projects) and procedural (skills).
- **Skills**: reusable playbooks stored as `SKILL.md`. You can write them, or Alf can propose one after solving something new (always with your approval).
- **Guard rails**: file tools are confined to the workspace and cannot touch credential folders, shell commands and deletes ask first, writes to external services ask first, stored secrets are removed from everything a model receives, dependency installs come from a fixed allow-list, memory refuses to store secrets, plugins must be trusted before they run, and uncached STT model downloads or remote audio/image uploads ask permission first.
- **Media**: images (Stable Diffusion API compatible), text-to-speech, speech-to-text, narrated videos, procedural animated scenes (GIF/MP4) and background music.
- **Documents**: Markdown, HTML, DOCX, PDF, spreadsheets, slides and charts; plain-text and config files such as `.gitignore` are written exactly as given.

## Requirements

- Python 3.10 or newer
- A model server with tool calling, for example Ollama (`ollama pull qwen3:8b`)
- `prompt_toolkit` for the multi-line prompt, Ctrl+J and the queue display (without it Alf falls back to a plain input line and says so)
- Optional: `keyring` (stores secrets in the macOS Keychain instead of a file)
- Optional system tools: `ffmpeg` (video, audio, music, microphone capture), `git`; macOS `say` or `piper` for speech; `swiftc` on macOS for native AVFoundation camera capture

## Install

```bash
python3 -m venv ~/.agent-venv && source ~/.agent-venv/bin/activate
pip install -e ".[all]"          # from a clone of this repository
pip install prompt_toolkit keyring   # multi-line prompt, Ctrl+J, Keychain storage
alf --help
```

Extras: `docs` (DOCX, XLSX, PPTX, PDF, charts), `web` (search, page parsing), `media` (Pillow), `stt` (faster-whisper), `stt-mlx` (mlx-whisper, Apple Silicon), `all`, `dev` (build and release tools). Inside Alf, `/doctor` shows what is missing and `/install` installs it after asking:

```text
❯ /doctor
❯ /install keyring
```

## Quick start

```bash
alf -w ~/projects/my-app                     # interactive, workspace = that folder
alf -w ~/projects/my-app "add a README and a .gitignore"    # one-shot
alf --voice --camera                         # start directly in voice + camera mode
python3 -m alf                               # same thing without the console command
```

Typical requests:

- "create a Flask API with tests"
- "research X and write a report in docs/"
- "make a sunset scene with a robot and put media/song.mp3 on it"
- "use gemini to refactor src/utils.py"
- "check my n8n workflows and tell me which are inactive" (after `/connect add`, see [Connecting external services](#connecting-external-services))

## How to talk to Alf

Talk to Alf the way you'd talk to a person: say what you want in one sentence, in **English or Persian**. You don't need special commands.

**Typing (CLI).** Type your request and press Enter, e.g. `open chrome and start sending mail to bob@example.com about lunch`, `what does service.py do?`, `ساعت چنده؟`. Every message is its own task. To continue an earlier one, say so ("follow up on the last task") or pick it with `/tasks`.

**Speaking: always-on service (`alf --service`).** Alf waits silently and acts only when you call it by name:

| You say | Alf does |
|---|---|
| "**Alf**, open Chrome" / "**Alfi**, what time is it in the US?" | runs it right away. Say the name and the request in one breath; a short pause after the name is fine |
| "**Alfi**" … (it answers "Yes?") … "check my email" | waits up to `followup_seconds` (10 s) for your request |
| "**الف**، کروم رو باز کن" / "**آلفی**، ساعت چنده؟" | the same, in Persian. The answer comes back in Persian, read with the Persian voice. If Whisper is unsure whether you spoke English or Persian, it tries both and keeps the more confident transcription |
| "Alf, speak Persian" / "الف، انگلیسی صحبت کن" / "Alf, reply in my language" | switches the answer language for all later requests (or back to automatic) |
| "Alf, open the camera and look at my desk" | opens the camera on demand and tells you it's on |
| "Alf, open Spotify" · "Alf, volume up" / "الف، صدا رو کم کن" · "Alf, pause the music" · "Alf, lock the screen" · "Alf, dark mode on" · "Alf, take a screenshot" | controls the computer (see below) |
| "Alf, stop service" | says goodbye and stops |

Also accepted: *Alfie, Alphy, Alfy, آلف, الفی*, and "hey Alf, …". The name can also come at the end: "check my email, Alfi".

What to expect:
- **Silence in standby.** After its startup introduction, Alf only speaks when called: "Yes?" for a bare call, a short "Got it." (or "باشه، فهمیدم.") when it has caught your request, then the answer. Turn the "Got it." off with `voice_service.acknowledge: false`. Anything said without its name is ignored. The terminal shows `· ignored no wake word: "…"`, and every utterance is logged to `~/.alf/voice.log`.
- **Talk normally, then pause.** Alf decides you've finished after about 0.6–0.9 s of silence (`voice_silence_sec`). Long requests are fine, up to `voice_max_seconds`.
- **Keep it near the mic, with music or TV down.** Background sound is filtered, but a clear voice works best (`/install webrtcvad` helps in noisy rooms).
- **Short spoken answers.** Long replies are read as a short summary; the full text is on screen.

**Several requests at once.** You don't have to wait. Say "Alf, …" again while it's still working, and it answers "Got it, I'll work on that too." and starts the new request in parallel. Answers are spoken one at a time, and Alf doesn't listen while it's talking, so it never hears itself. In the CLI, a prompt sent while a task runs also starts right away; up to `parallel_tasks` (default 3) run together, and more wait in the queue (`/queue`, `/cancel <n>`).

**Controlling the computer, with your permission.** Alf can open and quit apps, change the volume, control Music or Spotify, lock the screen, sleep the display, switch dark mode, turn Wi-Fi on or off, take a screenshot, empty the Trash, open System Settings, and read the battery or volume level. It **asks before acting**: out loud in the voice service ("I need your permission: Quit Spotify? Say yes or no." — no clear yes means no), or at the prompt in the CLI. Harmless things you asked for in so many words ("open Spotify", "volume up", "take a screenshot") run without a question; anything that can lose work or change your system (quit an app, lock, Wi-Fi off, empty the Trash) always asks. Set `/settings set system_confirm always` to be asked every time. If macOS blocks an action, Alf tells you where to allow it (System Settings → Privacy & Security → Automation, Accessibility or Screen Recording).

**Memory doesn't leak between requests.** Alf saves a fact only when you ask ("remember that…", "یادت باشه…") or tell it something about yourself, and looks up memory only when your request refers to the past ("like last time", "قبلا"). Background sound that Whisper turns into fake text (subtitle credits like "Sous-titrage ST' 501" or "Çeviri ve Altyazı") is thrown away before it can become a request.

**Speaking: one conversation (`/voice`).** No wake word needed. Just talk, and Alf stops listening when you pause (or press Enter). Say "stop" or press Ctrl+C to leave.

## Voice and camera

Alf can hear your voice, read your camera, consider vocal tone and facial expression cues, and speak answers aloud:

| Command / Flag | What it does |
|---|---|
| `/voice` | Start a voice conversation. Alf speaks `"Hi, I started listening."`, listens until you pause (or press **Enter**), speaks `"Finished listening."`, processes your prompt + vocal tone cues, prints and speaks the reply, and confirms `"Your request has been responded to."`. Say `"stop"` or press **Ctrl+C** to exit. |
| `/voice --once` | Run a single voice turn and return to the text prompt. |
| `/voice --cam` | Combine voice with a live camera snapshot (`+camera`) so Alf sees your surroundings and expression. |
| `/voice --manual` or `/voice <sec>` | Only Enter ends your message (`--manual`), or record for a fixed `<sec>` duration. By default Alf stops when you pause. |
| `/service start [--cam]` / `alf --service` | Run Alf as an always-on wake-word service: silent in standby, responds only when called by **`alf`** or **`alfi`** (or **الف** / **آلفی**), opens the camera when asked (`"Alf, open camera..."`), and yields the microphone automatically whenever another app (Zoom, Teams, etc.) or `/voice` is using it. |
| `/service stop\|status\|install\|uninstall` | Control the background service or install/remove a macOS `launchd` LaunchAgent (`~/Library/LaunchAgents/com.alf.voice.plist`). |
| `/camera [prompt]` (or `/see`) | Inform you that the camera is active, capture a frame (`~/.alf/last_camera.jpg`, native AVFoundation on macOS), analyze scene + apparent emotion/mood, and respond (and confirm). |
| `/speak` | Toggle speaking replies aloud for typed prompts. |
| `alf --voice`, `alf --camera`, `alf --speak` | CLI flags to start in voice mode, attach a camera frame to a one-shot task, or speak replies aloud. |

Notes:

- **Privacy & downloads**: Alf checks `/doctor` / STT readiness before opening the mic and asks permission before downloading an uncached Whisper model from Hugging Face or sending audio/images to any non-local server.
- **Vision model**: If your active model (such as `qwen3:8b`) is text-only, `/camera` detects it via Ollama and guides you to pull a local vision model (such as `moondream`, `qwen3-vl:4b`, or `gemma3:4b`) or configure a cloud vision provider. Override anytime with `/settings set vision.model <model>`.
- **Microphone & camera devices**: Virtual loopback drivers (e.g. Teams Audio, BlackHole) and macOS Screen Capture are skipped automatically; override with `/settings set mic_device <idx>` or `/settings set camera_device <idx>`.

### When does Alf stop listening?

In `/voice` and in the always-on service, Alf stops listening as soon as you **pause** (about 0.8 s; short commands like
"open chrome" end a little sooner, and long dictation allows short thinking pauses). Pressing Enter also stops it.
Background hum and single clicks are ignored, and one utterance is capped at 15 s.

- `/settings set voice_silence_sec 1.0`: wait longer before deciding you are done (if you get cut off). Use `0.6` for snappier replies.
- `/settings set voice_max_seconds 30`: allow longer dictation.
- `/install webrtcvad`: optional, more reliable speech detection in noisy rooms (`/settings set vad energy` turns it off).
- `/voice --manual`: the old behaviour, where only Enter ends your message.
- The always-on service prints what it ignored (`· ignored no wake word: "..."`) and keeps a log in `~/.alf/voice.log`.
  Set the languages you speak in `rules.json` → `voice_service.languages` (default `["en"]`, e.g. `["en", "fa"]`) so Whisper does not
  guess another language on short clips. The wake words also work in Persian (الف / آلفی).

### A natural voice, in English and Persian

Out of the box Alf speaks with the macOS `say` voice, which sounds robotic. Run `/tts install` once for natural local voices (nothing leaves your Mac):

| | voice | package | model |
|---|---|---|---|
| English | Kokoro-82M (`af_heart`; try `am_michael`, `bf_emma` — `/tts voices`) | `kokoro-onnx==0.6.1` (MIT) | ~350 MB from github.com/thewh1teagle/kokoro-onnx |
| Persian | Piper `fa_IR-ganji_adabi` — Iranian (Tehrani) accent, CC0 dataset; also `ganji`, `reza_ibrahim`, `amir` (`/tts voice-fa <name>`) | `piper-tts==1.8.0` (GPL-3.0, Open Home Foundation) | ~63 MB per voice from huggingface.co/rhasspy/piper-voices |

`/tts install en` or `/tts install fa` installs just one. Each step asks first. Packages are pinned to versions that were reviewed and installed as wheels only (no setup scripts run). Model files are checked against pinned SHA-256 hashes and rejected if they differ. Every reply is rewritten for listening before it's spoken: URLs, paths and symbols are not read out, and long answers become a short spoken summary while the full text stays on screen. It's spoken sentence by sentence, so the first words come quickly. `/tts` shows what's in use, and `/tts test` lets you hear it.

**Language.** Alf answers in the language you use. Say "speak Persian", "فارسی صحبت کن" or "answer in English" to switch for good; "reply in my language" goes back to automatic. The voice follows the reply: Persian text is read with the Persian voice. Voice input is limited to `voice_languages` (default English and Persian).

**Calling Alf (service).** See [How to talk to Alf](#how-to-talk-to-alf). By default Alf acts only when called by name. To keep talking without the name for a while after each answer, set `voice_service.conversation_seconds` (e.g. 20) in rules.json.

## Browser control

Name the browser in a prompt, or say it to the voice service ("alf, open chrome"):

```text
open chrome
open firefox and go to github.com
open gmail in chrome            open safari and search for python asyncio
open chrome and start sending mail
open chrome and start sending mail to bob@example.com about lunch
close chrome                    (asks first)
```

Plain commands like these run instantly, with no model call. Longer requests ("open chrome and write my boss that I'm sick")
go to the orchestrator, which writes the mail and opens a pre-filled compose window with `browser_compose_email`. You press Send yourself.
Supported: chrome, firefox, safari, edge, brave, chromium, opera, vivaldi, arc, or `browser` for the system default.
`/browser` lists the installed ones. Settings: `/settings set browser chrome`, `/settings set mail_web gmail|outlook|office|yahoo|proton|icloud|mailto`
(by default the web mail is guessed from your connected email account), `/settings set browser_fast_path false` to send every request to the model.

## Understanding a project's code

```text
/code                                   map of the workspace: entry points, core modules, import cycles, files and what they define (no model)
/code how does the voice service work?  answer with the CURRENT model (your /model choice, e.g. a local Ollama model)
/code --deep explain the architecture   summarize the key files first, then answer (summaries are cached per file)
```

You can also just ask in a prompt ("explain the architecture of this project") or use `@architect`, which can also write `docs/ARCHITECTURE.md`.
The orchestrator, coder and reviewer have the same `code_map` / `explain_code` tools. A sub-agent with its own model uses that model.
Each model call is kept within `code_ctx_chars` (default 12000) so it fits small local context windows. Raise it for bigger models.

## Working while a task runs

You do not have to wait for a task to finish. The prompt stays open while Alf works.

| You do this | What happens |
|---|---|
| Type a new request and press **Enter** | It is **queued**. It starts automatically when the current task is finished. |
| Press **Ctrl+J**, or start the line with `+ ` | The text is **attached to the running task**. The orchestrator reads it before its next step and adjusts its plan. (`+ ` works everywhere; Ctrl+J needs `prompt_toolkit`.) |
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
- Tasks run **one after another**, not in parallel.
- An attached note is read by the orchestrator. A sub-agent that is already in the middle of its work will not see it; the orchestrator passes it on at its next step. If the task has already finished, the note simply runs as the next task.
- Questions and approvals from a running task (`allow? [y/N]`, or a question to you) appear above the prompt. Type the answer at the prompt and press Enter.
- `/reset` and `/ws` are refused while tasks are running or queued. Use `/cancel all` first.
- While the prompt is open, the "thinking" spinner is turned off.

## Writing multi-line prompts

Enter sends the prompt, so a new line needs another key.

| Method | Works |
|---|---|
| **Esc**, then **Enter** (or **Option+Enter** when your terminal sends Option as Esc+) | everywhere `prompt_toolkit` is installed |
| **Shift+Enter** | after a one-time terminal setup (below) |
| Paste several lines | always; the whole paste stays in one prompt and Enter sends it |

Terminals send the same byte for Enter and Shift+Enter, so Alf can only see Shift+Enter if your terminal is set to send `Esc` followed by `Enter` (bytes `0x1b 0x0d`) for it. Run `/keys` in Alf to see the exact line for the terminal you are using, and `/keys test` to check what a key sends (Ctrl+D quits).

| Terminal | One-time setup |
|---|---|
| iTerm2 | Settings > Profiles > Keys > Key Mappings > **+** > press Shift+Return > Action: Send Hex Code > `0x1b 0x0d` |
| Ghostty | config: `keybind = shift+enter=text:\x1b\r` |
| kitty | `kitty.conf`: `map shift+enter send_text all \x1b\r` |
| WezTerm | `wezterm.lua` keys: `{ key = "Enter", mods = "SHIFT", action = wezterm.action.SendString("\x1b\r") }` |
| VS Code terminal | `keybindings.json`: `{ "key": "shift+enter", "command": "workbench.action.terminal.sendSequence", "args": { "text": "\u001b\r" }, "when": "terminalFocus" }` |
| macOS Terminal.app | Shift+Return cannot be remapped. Turn on Settings > Profiles > Keyboard > "Use Option as Meta key" and press Option+Enter. |

Sample:

```text
❯ write a script that
  1. reads data.csv      <- Shift+Enter (or Esc, Enter) between lines
  2. prints the totals
  <Enter sends all three lines as one request>
```

Terminals that report Shift+Enter as `ESC [ 13 ; 2 u` or `ESC [ 27 ; 2 ; 13 ~` work without any mapping.

## Using other models (Gemini and more)

Name a model or provider in your request, and Alf uses it as a **sub-agent**:

```text
use gemini to create a REST API in src/api
@gemini add type hints to utils.py
با gemini یک اسکریپت بنویس
```

How it works:

1. Alf looks for the name in your models (`/model`) and on your model server.
2. If the model is not set up yet, Alf tells you and asks for an API key or token (input is hidden). It checks the key by listing the provider's models, lets you pick one (the newest Flash model is the default for Gemini), and saves it in `~/.alf/settings.json` (file mode 600). If `GEMINI_API_KEY` is set in your environment, Alf offers to use it and stores only `env:GEMINI_API_KEY`. A token can also be a vault reference such as `vault:gemini-key` (see [Secrets and the vault](#secrets-and-the-vault)).
3. The model becomes an extra agent with the coding, research and writing tools. The **orchestrator keeps running on your default model**, hands the job to that agent, checks the result and talks to you. The sub-agent never asks you anything directly.
4. External connections (see below) are **not** available to these agents unless you grant them explicitly with `/connect grant`, because everything a connection returns would be sent to that model's provider.

Built-in providers (OpenAI-compatible endpoints): `gemini` (`https://generativelanguage.googleapis.com/v1beta/openai/`), `openai`, `openrouter`. For any other provider, register it yourself:

```text
/model add my-model --url [https://api.example.com/v1](https://api.example.com/v1) --token env:MY_API_KEY
use my-model to summarize docs/notes.md
```

Notes:

- The model that runs the orchestrator itself is ignored when you mention it.
- A mention only counts after words like `use`, `using`, `with`, `via`, `ask` (or `با` / `از` / `توسط`), after `@`, or at the start of a line followed by a comma. "create a gemini constellation script" does not switch models.
- Keep tokens out of git. Use `env:VARIABLE_NAME` or `vault:NAME` for workspace settings.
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

```python
# my_package/alf_plugin.py
def register(api):
    @api.tool("Say hi.", name=("string", "Who"))
    def say_hi(name):
        return "hi " + name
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

**Servers that need a token.** Put the token in the vault and pass it as an environment variable of the server process. `mcp.json` then holds only the reference:

```text
/vault set notes-token
/mcp add notes --env NOTES_TOKEN=vault:notes-token npx -y some-notes-mcp-server
```

`--env KEY=env:NAME` reads the value from your shell environment instead. A literal value (`--env KEY=abc`) is accepted but stored as plain text, and Alf warns you.

## Connecting external services

Use `/connect` to let Alf work with the services you already use: **Figma**, **IMAP/SMTP email servers**, **Gmail**, **Google Drive**, **Google Calendar**, **GitHub**, **Slack**, **Notion**, **Linear**, **Jira**, **n8n**, websites, and any REST API. You add a **connection** once (with `/connect add` or by asking Alf, which runs `setup_connection` using hidden terminal prompts). After that you ask in plain language, for example "list my unread emails", "check comments on my Figma file", or "run my daily report workflow in n8n", and the agent calls the service for you.

### How it works

- You create connections yourself with `/connect` (or approve `setup_connection`). Secrets are always entered directly into the vault in the terminal — never pasted into chat.
- Agents get `connector_list` and `connector_call` for HTTP/REST/OAuth services (such as Figma, GitHub, Slack, Notion, Linear, Jira, Google APIs, n8n), plus `email_list`, `email_read`, and `email_send` for IMAP/SMTP email servers. Default grants include `orchestrator` and `researcher`.
- Every connection has a policy: allowed host, allowed paths, read-only or ask-before-writing, a rate limit, and the list of agents that may use it.
- Before every model call, Alf removes any stored secret value from the messages. Results from a service are cut to 6000 characters and marked `UNTRUSTED CONNECTOR OUTPUT`.
- Every call is written to `~/.alf/audit.log`.

### Quick start

```text
/connect add my-n8n --preset n8n --url [https://n8n.example.com](https://n8n.example.com) --grant researcher
```

Alf asks for the API key with hidden input and stores it in the vault. Then check it and use it:

```text
❯ /connect test my-n8n /api/v1/workflows
❯ list my n8n workflows and tell me which ones are inactive
```

### Use cases

Each case shows the command that sets it up and a request you can type afterwards.

**1. n8n: read workflows and trigger a webhook.** n8n's public API uses the `X-N8N-API-KEY` header. The preset allows `/api/v1/`, `/webhook/` and `/webhook-test/` and asks you before every write (a webhook trigger is a POST).

```text
/connect add my-n8n --preset n8n --url [https://n8n.example.com](https://n8n.example.com) --grant researcher --grant coder
```

```text
❯ list my n8n workflows
❯ trigger the webhook daily-report in n8n with {"day": "monday"}
  Allow?  my-n8n: POST [https://n8n.example.com/webhook/daily-report](https://n8n.example.com/webhook/daily-report)  body: {"day": "monday"}
  allow? [y/N] y
```

**2. A service on your own machine or network.** Add `--local`. Without it, Alf refuses plain `http` and private or loopback addresses.

```text
/connect add n8n-local --preset n8n --url http://localhost:5678 --local
```

**3. Gmail, read only.** Create an OAuth client of type "Desktop app" in your own Google Cloud project and enable the Gmail API. Then:

```text
/connect add mail --preset gmail --client-id <your-client-id>
```

Alf asks for the client secret (hidden), opens your browser to sign in (authorization code with PKCE on a loopback port) and keeps the refresh token in the vault. The preset requests only the `gmail.readonly` scope.

```text
❯ show the subjects of my 5 newest unread emails
❯ find emails from my bank this month and summarize them
```

To allow sending, add the send scope and ask-before-write: `/connect add mail-send --preset gmail --client-id <id> --scope https://www.googleapis.com/auth/gmail.send --policy ask --path /gmail/v1/users/me/messages/send --grant coder`. Keep reading and sending in separate connections and give them to different agents.

**4. Google Drive, read only.**

```text
/connect add drive --preset drive --client-id <your-client-id>
```

```text
❯ list the 10 most recently changed files in my Drive
❯ find the file named "budget" in Drive and summarize it
```

**5. A website or documentation (no login).** Limit it to the part of the site you want:

```text
/connect add docs --preset website --url [https://docs.example.com](https://docs.example.com) --path /guide/
```

```text
❯ read the installation page in docs and list the steps
```

**6. Any REST API with a bearer token.**

```text
/connect add tickets --preset rest --url [https://api.example.com](https://api.example.com) --path /v1/tickets --path /v1/users
```

Alf asks for the token (hidden). If the token is already in an environment variable, skip the prompt: `--secret env:TICKETS_TOKEN`.

**7. APIs that use another login style.**

```text
/connect add wiki   --auth basic  --user me        --url [https://wiki.example.com](https://wiki.example.com)
/connect add maps   --auth query  --param api_key  --url [https://maps.example.com](https://maps.example.com)
/connect add custom --auth header --header X-Api-Key --url [https://api.example.com](https://api.example.com)
```

**8. Storage services.** Dropbox, OneDrive/Microsoft Graph and similar services that accept a bearer token or OAuth work through `--preset rest` (or `--auth oauth` with `--auth-url`, `--token-url` and `--scope`). Services that need request signing, such as S3, are not supported yet.

```text
/connect add files --auth oauth --url [https://graph.example.com](https://graph.example.com) --client-id <id> --auth-url [https://login.example.com/authorize](https://login.example.com/authorize) --token-url [https://login.example.com/token](https://login.example.com/token) --scope files.read --path /v1/drive/
```

**9. Allow writes, with approval.** Connections are read-only unless you switch them:

```text
/connect policy tickets ask      # POST, PUT, PATCH and DELETE are allowed, each one after you approve it
/connect policy tickets read     # back to read-only
```

**10. Choose who may use a connection.** The default is `researcher`. Cloud sub-agents (for example `gemini`) are not allowed unless you add them, and Alf asks you to confirm because that provider receives whatever the connection returns.

```text
/connect grant my-n8n coder
/connect ungrant my-n8n researcher
```

**11. Rotate or remove.**

```text
/connect oauth mail          # sign in again (for example after a Google permission change)
/connect remove mail         # revokes the token at the provider when it has a revoke URL, then deletes the secrets
/vault set conn.my-n8n       # replace a stored API key (the vault name of connection my-n8n)
```

**12. Figma.** Uses a Personal Access Token (`X-Figma-Token`) against `https://api.figma.com/v1/`:

```text
/connect add figma --preset figma
❯ /connect test figma /v1/me
❯ read the comments and frame structure of Figma file <file_key>
```

**13. Email servers (IMAP read + SMTP send).** Works with Gmail, Outlook/Office365, iCloud, Yahoo, Fastmail (hosts/ports inferred from your email address), or any custom `--imap` / `--smtp` server:

```text
/connect add workmail --preset email --user you@gmail.com --policy ask
❯ /connect test workmail
❯ list my 10 newest unread emails in workmail and summarize them
❯ send an email via workmail to bob@example.com with subject "Status"
```

### Command reference

| Command | What it does |
|---|---|
| `/connect` or `/connect list` | list connections, what each allows and who may use it |
| `/connect add <name> [options]` | create or replace a connection (see options below) |
| `/connect show <name>` | print the settings of a connection (references only, never secrets) |
| `/connect test <name> [path]` | do a read-only test call; the default path is the first allowed path |
| `/connect policy <name> read\|ask` | read-only, or allow writes after approval |
| `/connect grant <name> <agent>`, `/connect ungrant <name> <agent>` | choose which agents may use it |
| `/connect oauth <name>` | sign in again |
| `/connect remove <name>` | delete it, revoke the token if possible, delete its secrets |

Options of `/connect add`:

| Option | Meaning |
|---|---|
| `--preset rest\|website\|n8n\|figma\|email\|gmail\|drive\|gcalendar\|github\|slack\|notion\|linear\|jira` | defaults for URL, login style, allowed paths and policy (default `rest`) |
| `--imap HOST[:PORT]`, `--smtp HOST[:PORT]` | IMAP/SMTP server hosts for `--preset email` (auto-inferred for common providers) |
| `--url <url>` | base URL of the service (`https` unless `--local`) |
| `--auth none\|bearer\|header\|basic\|query\|oauth` | how the credential is sent |
| `--header NAME`, `--param NAME`, `--user NAME` | header name, query parameter name, or user name for `header`, `query` and `basic` |
| `--secret REF` | use `env:NAME` or `vault:NAME` instead of being asked for the secret |
| `--path PREFIX` | allowed path prefix; repeat the option for several (default `/`) |
| `--host HOST` | allowed host; repeat for several and include the main host too (default: the host of `--url`) |
| `--policy read\|ask` | read-only (default) or ask before every write |
| `--grant AGENT` | agents that may use it; repeat for several (default `researcher`) |
| `--local` | allow `http` and private or local addresses |
| `--rate N` | maximum calls per minute (default 30) |
| `--desc TEXT` | description shown to the agents |
| `--client-id`, `--auth-url`, `--token-url`, `--revoke-url`, `--scope` | OAuth settings (the Google presets fill in the URLs; `--scope` can be repeated) |

To change a connection, run `/connect add` again with the same name. Use `--secret vault:conn.<name>` to keep the stored secret.

### Rules, constraints, and daily platforms (`rules.json`)

To enforce strict tool/command/path permissions and list your daily email addresses and third-party platforms in one file, use `~/.alf/rules.json` (global) or `<workspace>/.alf/rules.json` (per-project). See [rules.sample.json](rules.sample.json) for the full sample format:

```text
/rules init        # creates ~/.alf/rules.json and ~/.alf/rules.sample.json
/rules show        # inspect merged rules, wake words, constraints, and platforms
/rules sample      # print and regenerate ~/.alf/rules.sample.json
/rules sync        # register your non-placeholder platforms & emails into /connect (asks permission; reads secrets via vault/env)
```

Example `~/.alf/rules.json`:

```json
{
  "version": 1,
  "wake_words": ["alf", "alfi"],
  "voice_service": {
    "require_wake_word": true,
    "avoid_mic_collision": true,
    "chunk_seconds": 3,
    "followup_seconds": 8,
    "open_camera_on_camera_command": true,
    "speak_replies": true
  },
  "constraints": {
    "require_permission_for": ["shell", "write_file", "delete_path", "move_path", "camera", "external_read", "external_write", "email_send", "download", "install"],
    "allowed_tools": [],
    "denied_tools": [],
    "blocked_paths": ["~/.ssh", "~/.aws", "~/.gnupg", "~/.alf"],
    "blocked_commands": ["rm -rf /", "sudo ", "mkfs", "dd if="],
    "never_auto_approve_in_service": true
  },
  "platforms": {
    "personal-email": {
      "preset": "email",
      "user": "you@gmail.com",
      "imap": "imap.gmail.com:993",
      "smtp": "smtp.gmail.com:465",
      "secret": "vault:conn.personal-email",
      "policy": "ask"
    },
    "figma": {
      "preset": "figma",
      "secret": "vault:conn.figma",
      "policy": "read"
    }
  }
}
```

Alf enforces `constraints` before every tool call and never runs disallowed tools or unapproved commands (especially in `--service` mode, where auto-approve is disabled).

### Secrets and the vault

Secrets are stored in the macOS Keychain when `keyring` is installed, otherwise in `~/.alf/vault.json` (mode 600, not encrypted). Configuration files only contain references:

| Reference | Meaning |
|---|---|
| `vault:NAME` (or `keychain:NAME`) | a secret stored with `/vault set NAME` |
| `env:NAME` | a variable from your shell environment |

```text
/vault                    # list the names (values are never shown)
/vault set gemini-key     # hidden prompt
/vault remove gemini-key
/model token gemini vault:gemini-key
```

### What protects you

- **The model never holds a credential.** Alf adds it to the request, and stored secrets (and OAuth access tokens) are removed from the messages before every model call, local or cloud.
- **Protected folders.** File tools and shell commands are blocked from `~/.alf`, `~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.config/gcloud`, `~/Library/Keychains` and `<workspace>/.alf`. This matters if your workspace is your home folder. Add more with `/settings set protected_paths '["~/secrets"]'`.
- **Narrow reach.** Each call is limited to the connection's host and allowed paths. Redirects are not followed, `..` in paths is rejected, plain `http` and private addresses need `--local`.
- **Writes need you.** A POST, PUT, PATCH or DELETE is refused on a read-only connection, and on an `ask` connection you see the exact call before it is sent.
- **Content is untrusted.** An email or web page can contain instructions aimed at the agent. Alf labels connection output as untrusted and the agents are told not to follow it. For the same reason, keep connections that read private data apart from connections that can send or publish, and grant them to different agents.
- **Audit.** `~/.alf/audit.log` has one JSON line per call (time, agent, connection, method, path, status) and never a secret.

Limits: redaction removes exact secret values, so a service that echoes a transformed secret is not caught. The shell guard looks for protected paths in the command text, and a determined command can get around it, so read the commands you approve. Without `keyring` the vault file is not encrypted.

## Your social accounts (Facebook, Instagram, LinkedIn, TikTok)

Alf can work in your own social accounts for you, for example *"Alf, check my LinkedIn invitations and tell me which are from real people"*.
It opens the pages in its own private browser window, reads them, and judges each person with the checklist in the built-in
`social-accounts` skill (mutual connections, account history, consistent identity, scam signs...). Then it asks you what to do.

```text
/social add my-linkedin linkedin     # asks for your login and password (hidden); kept in the vault / OS keychain
/social login my-linkedin            # opens Alf's private window and logs in; finish any code or captcha there
```

Then just ask: "check my LinkedIn invitations", "are my new Facebook friend requests real?", "any new Instagram messages?".

How your account stays safe:

- **The model never sees your login.** It only knows the account name (`my-linkedin`). Alf types the login itself, and only into a
  login page whose real address belongs to that platform. The login is removed from every page before the model reads it.
- **Nothing is done in your name without you.** Reading is free. Every action asks you first, every time: accept, decline, follow,
  connect, like, comment, post, share, send, unfollow, block, and any text Alf would type (except a search). `/yes` does not skip
  these questions, and in the voice service they are asked out loud. Only you can lift this for one kind of action, by typing
  `/social grant my-linkedin accept_request --minutes 30` (or `--always`). The model cannot create grants. Undo them with
  `/social revoke my-linkedin all`.
- **Private pages stay local.** Pages are only shown to a local model. If your model runs on a remote server, Alf refuses until you type
  `/social remote on`. Your login is never sent either way.
- **A separate, locked browser.** It uses its own profile in `~/.alf/social` (folder mode 700, which Alf's file and shell tools may not
  touch). It is controlled through a private pipe, not a network port, so no other program can take it over. It only browses the
  platform's own domains, and links to other sites are refused. Text on pages is treated as untrusted, so instructions written in a
  message or profile are ignored.
- **Slow and limited.** It pauses between steps and allows at most `max_actions_per_hour` actions. Everything it did, or was refused, is in
  `/social log`. `/social remove <name>` deletes the login, the signed-in profile and the grants.

Site addresses, page names and action words are not in Alf's code. They live in the skill's data file `alf/skills/social-accounts/platforms.json`.
To change or add a platform, put your own copy at `~/.agent_memory/skills/social-accounts/platforms.json`. A project folder's copy is never used.
Needs a Chrome-family browser (Chrome, Edge, Brave, Chromium, Vivaldi) on macOS or Linux.

> Automating a personal account may be against a platform's terms. Sites can also ask for extra verification or limit accounts that act
> like bots. Alf keeps a human pace and only does what you approve, but the risk is yours to judge.

## Working in a project folder and Git

Shell commands run in the **project folder of the task**: Alf takes the folder that contains the task's expected files. You can see it in the approval box, for example `$ cd '/Users/you/proj' && git add .`.

- A command that fails with exit code 2 or higher makes the delegated task report `FAILED`, even if the expected files exist. Alf then retries or tells you what went wrong.
- Empty files are not accepted as finished work. A README, `.gitignore` or source file must have real content.
- If the same failing call is repeated three times, Alf stops that task instead of looping.
- To keep everything inside one project, start Alf with `alf -w <project folder>`.

Sample:

```bash
alf -w ~/projects/demo "create hello.py that prints hello, then git init and commit it"
git -C ~/projects/demo log --oneline      # check the result yourself
```

## Memory

Alf remembers facts about you and your projects between sessions. You can inspect and edit everything. Memory refuses to store secrets such as keys and passwords.

```text
/memory                                   show what is stored
/memory add I prefer pytest over unittest
/memory forget 146859                     remove one item by its id
/memory clear episodic                    clear one kind of memory
/cog off                                  turn think/act/reflect and memory off for this session
```

## Configuration

Settings live in `~/.alf/settings.json` (global) and `<workspace>/.alf/settings.json` (this project; overrides global). Order of precedence: built-in defaults and environment variables, then global, then workspace, then a model chosen with `/model` in the session. Models, URLs and tokens are stored there; a token can be literal, `none`, `env:VARIABLE_NAME` or `vault:NAME`. Use `/model` to list and switch, `/model add` to register a model, and `/settings` to inspect or edit. Keep `.alf/` out of git if a workspace file holds a token.

Sample `~/.alf/settings.json`:

```json
{
  "default_model": "qwen3:8b",
  "max_steps": 40,
  "protected_paths": ["~/secrets"],
  "models": {
    "qwen3:8b": { "base_url": "http://localhost:11434/v1", "token": "none" },
    "gemini":   { "base_url": "[https://generativelanguage.googleapis.com/v1beta/openai/](https://generativelanguage.googleapis.com/v1beta/openai/)", "token": "vault:gemini-key" }
  }
}
```

Edit from inside Alf instead of by hand:

```text
/settings                                  show the merged settings (tokens masked)
/settings set max_steps 40
/settings set protected_paths '["~/secrets"]'
/settings set speak true --workspace       only for this project
/settings unset max_steps
```

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_BASE_URL` | `http://localhost:11434/v1` | OpenAI-compatible endpoint |
| `AGENT_MODEL` | `qwen3:8b` | model name (also `/model <name>`) |
| `IMAGE_BACKEND` | `a1111` | `a1111` (Stable Diffusion WebUI API, Draw Things) or `openai` |
| `IMAGE_URL` | `http://127.0.0.1:7860` | image server |
| `IMAGE_MODEL`, `IMAGE_API_KEY` | empty, `none` | model and key for the image server |
| `VISION_MODEL`, `VISION_URL`, `VISION_API_KEY` | empty | optional vision model override (also `/settings set vision.model <m>`) |
| `STT_MODEL`, `STT_LANG`, `STT_URL`, `STT_API_KEY` | empty | Whisper model/language or optional remote STT endpoint (`/settings set stt.*`) |
| `ALF_VOICE`, `ALF_SPEECH_RATE` | empty | macOS `say` / Piper voice name and speaking rate (`/settings set voice ...`) |
| `CAMERA_DEVICE`, `MIC_DEVICE` | auto | override default camera or microphone device (`/settings set camera_device ...`) |
| `AGENT_MEMORY_DIR` | `~/.agent_memory` | where memory and skills live |
| `ALF_HOME` | `~/.alf` | settings, plugins, MCP, vault and connection configuration |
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
| `/connect`, `/connect add\|show\|test\|policy\|grant\|ungrant\|oauth\|remove` | external services (n8n, Gmail, Drive, websites, REST APIs) |
| `/vault`, `/vault set\|remove <name>` | secrets (values are never shown) |
| `/social`, `/social add\|login\|grant\|revoke\|remote\|log\|close\|remove` | your social accounts: logins in the vault, every action asks you |
| `/keys`, `/keys test` | which keys do what, how to set up Shift+Enter, and a key tester |
| `/model`, `/model <name>`, `/model add\|token\|default\|remove` | list, switch and manage models and tokens |
| `/settings`, `/settings set <key> <value> [--workspace]` | show and edit settings |
| `/plugins`, `/plugins new\|trust\|reload` | manage plugins |
| `/mcp`, `/mcp add <name> [--env KEY=REF] <command>`, `/mcp remove <name>` | manage MCP tool servers |
| `/tools`, `/doctor`, `/install [name]` | tools per agent, dependency check, install |
| `/memory`, `/memory add <fact>`, `/memory forget <id>`, `/memory clear <kind>` | inspect and edit memory |
| `/skills`, `/skill new\|add\|show\|delete\|on\|off` | manage skills |
| `/cog on\|off` | toggle think/act/reflect and memory |
| `/ws <path>`, `/yes`, `/speak` | workspace, auto-approve, read replies aloud |
| `/voice [--cam] [--once] [--manual] [sec]` | hands-free voice conversation (stops listening when you pause, or press Enter; say `stop` or Ctrl+C to exit) |
| `/service [status\|start\|stop\|install\|uninstall]` | always-on wake-word (`alf` / `alfi`) voice & camera service (yields mic when busy) |
| `/rules [show\|init\|sample\|sync]` | inspect/create `~/.alf/rules.json`, print sample format, sync platforms |
| `/camera [prompt]` (or `/see`) | capture camera frame, read scene + user emotion, and respond |
| `/rtl auto\|native\|shape\|off`, `/clear` | Persian/Arabic display mode, clear the screen |
| `/reset`, `/splash`, `/help`, `/exit` | reset the conversation, splash, help, quit |

| Key | What it does |
|---|---|
| **Enter** | send the prompt (queue it if a task is running) |
| **Shift+Enter**, or **Esc** then **Enter** | new line inside the prompt (Shift+Enter needs a one-time terminal setup, see [Writing multi-line prompts](#writing-multi-line-prompts)) |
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

```text
/skills                 list skills
/skill new my-skill     create a skill
/skill off my-skill     turn one off without deleting it
```

## Where Alf stores things

| Path | Content |
|---|---|
| `~/.alf/settings.json` | global settings, models and token references (mode 600) |
| `~/.alf/rules.json`, `~/.alf/rules.sample.json` | constraints, wake words, and daily email/platform definitions (and sample format) |
| `<workspace>/.alf/settings.json` | project settings (overrides global) |
| `~/.alf/vault.json` | names of stored secrets; the values too when the macOS Keychain (`keyring`) is not available (mode 600) |
| `~/.alf/connectors.json` | your connections: hosts, paths, policy, references to secrets (never secrets) |
| `~/.alf/audit.log` | one line per call to an external service |
| `~/.alf/plugins/<name>/` | your plugins |
| `<workspace>/.alf/plugins/<name>/` | project plugins |
| `~/.alf/plugins.trust.json` | hashes of the plugins you approved |
| `~/.alf/mcp.json`, `~/.alf/mcp-<name>.log` | MCP servers (with secret references) and their logs |
| `~/.agent_memory/` | memory and skills |
| `~/.agent_history_pt` | prompt history |

## Project layout

| Module | Role |
|---|---|
| `alf/core.py` | config, client, workspace root, tool registry |
| `alf/settings.py` | settings files, models and tokens, `/model` and `/settings` |
| `alf/fs.py`, `web.py`, `docs.py`, `media.py`, `camera.py`, `scene.py`, `music.py` | tools (files, web, docs, speech/audio/video, camera vision, scenes, music) |
| `alf/agents.py` | orchestrator and specialist agents |
| `alf/memory.py`, `reasoning.py`, `cognition.py` | memory, think/act/reflect, memory commands, terminal UI |
| `alf/runner.py` | tool-calling loop and delegation |
| `alf/workdir.py` | project folder for shell commands, honest exit codes |
| `alf/session.py` | prompt queue, attach, cancel, multi-line keys, `/keys`, questions from running tasks |
| `alf/models.py` | other models as sub-agents |
| `alf/plugins.py` | plugins, pip entry points, MCP client |
| `alf/vault.py` | secret storage, references, redaction before model calls, protected folders, `/vault` |
| `alf/connectors.py`, `email_conn.py` | external services: policy, OAuth, `connector_call`, IMAP/SMTP email, audit log, `/connect` |
| `alf/rules.py`, `service.py` | constraints/rules & platform sync (`/rules`), always-on wake-word & camera service (`/service`, `--service`) |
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
- **`No module named 'prompt_toolkit'`, or Ctrl+J and Esc+Enter do nothing**: install it in the same virtual environment with `pip install prompt_toolkit`, then restart Alf. `/keys` tells you whether it is available.
- **Shift+Enter sends the prompt**: your terminal sends the same key as Enter. Set it up as described in [Writing multi-line prompts](#writing-multi-line-prompts), then check with `/keys test` (it should print `escape` and then `c-m`).
- **Ctrl+Enter acts like Enter**: use Ctrl+J, or map Ctrl+Enter in your terminal to send a line feed.
- **A plugin shows "not trusted yet"**: review it with `/plugins trust <name>`. The message also appears after you change a plugin's code.
- **`use gemini ...` asks for a key every time**: the key could not be saved. Check that `~/.alf/settings.json` is writable, or set `GEMINI_API_KEY`.
- **An MCP server does not start**: run its command in a normal terminal first and check `~/.alf/mcp-<name>.log`.
- **`no connection 'x' is available to coder`**: the agent is not allowed to use it. Run `/connect grant x coder`.
- **`'x' is read only`**: allow writes with `/connect policy x ask`.
- **`path not allowed`**: the path is outside the connection's `--path` prefixes. Run `/connect add` again with the same name and the right prefixes.
- **`only https is allowed` or `points to a private or local address`**: the service is on your machine or network. Add it with `--local`.
- **`host not allowed`**: the request tried another host (for example after a redirect). Redirects are not followed; add the host with `--host` if you trust it.
- **`not authorized yet` or `authorization expired`**: run `/connect oauth <name>`.
- **Google returns no refresh token**: remove Alf at [myaccount.google.com/permissions](https://myaccount.google.com/permissions), then run `/connect oauth <name>` again.
- **`the secret for 'x' is missing`**: store it with `/vault set <name>` (the message shows the name).
- **`... is protected (it may hold credentials)`**: Alf blocks its tools from credential folders on purpose. Keep project files outside them.

## License

Copyright (c) 2026 Amirhossein Ashouripourkoupass. All rights reserved. See [LICENSE.md](LICENSE.md).