# Changelog

## Unreleased

- **Model page: a model list per provider.** The model field is a searchable list filled from the provider's own
  listing (ChatGPT plan, Anthropic, OpenAI, OpenRouter, xAI, Ollama, LM Studio, custom), with display names,
  reasoning levels, context window and price where the provider gives them; any id can still be typed, and the
  recommended models show when the listing can't be reached.
- **Usage and limits card.** ChatGPT plan: the 5-hour and weekly limits, credits and plan, from the endpoint the
  Codex CLI's `/status` reads (`/wham/usage`) and the `x-codex-*` headers of every answer. API keys: the rate limits
  of the last answer (`anthropic-ratelimit-*`, `x-ratelimit-*`); OpenRouter: the key's credit. Plus Dictator's own
  requests today against the daily limit.
- **Claude Code in the provider list.** Anthropic doesn't allow the Claude plan login in other apps, so it is never
  Dictator's model source; the entry shows Claude Code's models (saving writes Claude Code's default model, as
  `/model` does), its 5-hour and weekly limits through an opt-in status line bridge (restorable, never replaces an
  existing status line silently), and token use per model from its session logs with an API-price estimate. A
  button moves Dictator's agent to Claude with an API key.

## 0.2.0 — 2026-12-03

First release with a Windows installer.

- **Dictator-Setup.exe** (Inno Setup, ~4 MB, Uzbek / English / Russian): asks for install rights (UAC) and then, in
  order, **Permissions** (microphone, start with Windows, keep awake, full control or Docker isolation), **AI model**
  (ChatGPT plan, Claude, OpenAI, OpenRouter, Grok, Ollama Cloud, local Ollama with a model, LM Studio) and
  **Speech model** (Whisper, GPU-aware), then **Required components** (Hermes agent, NVIDIA CUDA acceleration,
  Docker Desktop, PATH, shortcuts). Everything else is downloaded and verified without further questions: uv and
  CPython (SHA-256 pinned), every library from `uv.lock` (hash-checked), the Visual C++ runtime (Microsoft
  signature checked), Hermes Agent (official installer, pinned commit), the Whisper model, Ollama (SHA-256 pinned)
  and the chosen local model. If Python or the libraries can't be installed, Setup stops before copying anything.
- Unattended install (`/VERYSILENT /PROVIDER= /WHISPER= /MODE= ...`) and uninstall that can keep or remove the
  user's data.
- GitHub Actions: CI (lint, tests, installer compile) and a tag-triggered release that installs the built Setup on a
  clean runner before publishing it.
- The CUDA libraries (~1.5 GB) moved to their own `cuda` extra, installed only on PCs with an NVIDIA GPU.
- Docker (isolated) mode now builds from an installed copy: the Dockerfiles ship in the wheel and the build context
  gets this PC's root CAs (TLS-inspecting networks).
- Dictator holds a named mutex so Setup/Uninstall ask to quit it instead of replacing files in use.
- Telegram-style chat list and chat view, one Settings page with a first-run guide, day/night themes, a local deep
  memory server, Chrome and power control.

## 0.1.0

Port of the macOS app's areas: proxy, Hermes runtime (native and Docker), Telegram user client and bot, dictation,
Windows control, memory, automation, tools, desktop UI and CLIs.
