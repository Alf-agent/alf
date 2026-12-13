# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-14

### Added
- Package layout (`alf/`) with modules for core, tools, agents, memory, reasoning, runner and CLI; `alf` console command and `python -m alf`.
- Orchestrator with seven specialist agents (coder, tester, reviewer, researcher, writer, designer, downloader).
- Think, Act, Reflect loop around every request, with a visible plan and a self-check that can trigger one retry.
- Memory: working, episodic and semantic memory plus procedural memory as skills (`SKILL.md`); `/memory`, `/skill`, `/skills` and `/cog` commands; context compaction.
- Skills can be written by the user or proposed by the agent (always with user approval).
- Animated scene engine (`make_scene`, `make_quick_scene`) and background music for videos (`add_music`).
- Splash screen and framed prompt.
- Pre-flight capability checks, `/doctor`, guarded dependency installation.
- `/model` lists, switches, adds, and removes models; a new model asks for its server URL and token.
- `/settings` and the settings files `~/.alf/settings.json` and `<workspace>/.alf/settings.json` (workspace overrides global).
- `alf -m <model>` to start with a chosen model.

### Changed
- `create_document` writes plain-text and config files (for example `.gitignore`) exactly as given.