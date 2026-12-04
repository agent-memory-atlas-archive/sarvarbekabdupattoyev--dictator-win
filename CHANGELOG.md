# Changelog

## Unreleased

- **Settings of each chat** (`core.chat_settings`, `chat-settings.json`). The header of every desktop chat has a
  model pill and a ⚡ button:
  - Model: "Default — <model>" (the Model page's), a model from the provider's catalog, or any id ("Another
    model…"). The chat's model is kept with the provider it was picked for and used only while that provider is
    configured. Hermes gets it per request (`model` + `provider: "custom"`); the proxy lets the models chats picked
    through like the default (`LLMPolicy.chat_models`). In any chat, also the bot chat: `/model`, `/model <id or
    part of it>`, `/model default`; `/status` shows the chat's model.
  - Bypass per chat: follow the global switch, on or off for this chat alone (a chat's own choice wins). It is kept
    in the sealed snapshot (extra `chat-bypass`), so a hand edit can't turn it on and a snapshot that fails its
    check loses every "on"; Lockdown still turns it off everywhere. Turning it on asks first in the app, and from a
    chat (`/bypass on|off|default`) only the desktop chats can turn it on; `/bypass all on|off` is the global
    switch. Approvals check the bypass of the chat that asks (`ConfirmRequest.chat`).
  - Deleting a chat forgets its settings.
- **Chrome: the user's own Chrome, in its own tab group** (`winctl/chrome.py`). With the Playwright Extension
  installed in the user's Chrome (Chrome Web Store), the agent works in that Chrome, where the user is signed in:
  Playwright MCP `--extension --profile-dir-name <profile> --session-name Dictator --session-color blue`, so its
  tabs go into one "Dictator" tab group, open in the background, and the extension lets it reach only those tabs —
  the user's other tabs are never touched. The profile with the extension is found from the folder names (the last
  used one first). The extension's token (optional: no "Allow" click per connection) is kept with DPAPI as an
  internal secret the agent never sees, and is passed only in the process environment, never in `mcp.json`.
  - Without the extension, or when the user's Chrome can't be reached during a call ("extension did not connect",
    no browser), the call is retried once in the fallback window, with a note to the agent, and auto mode stays on
    the fallback until the user changes something or Dictator restarts. Modes (Windows page → Chrome): my own
    Chrome, else Dictator's profile (default) · my own Chrome, else an incognito-like window (`--isolated`) ·
    always Dictator's profile · always incognito. Without Google Chrome, Microsoft Edge (`--browser msedge`).
  - Acting watch runs never use the user's own Chrome: they run in a separate process (`chrome~acting`) with
    Dictator's profile, whose downloads land in `~/.dictator-chrome-files` as the Telegram gate expects.
  - `MCPServers.adapters`: a server can pick the configuration each call runs with, switch to a fallback and
    describe itself in `list_mac_tools` (`note`); a changed launch restarts the process.
- **Big files from the PC on Telegram, up to Telegram's own limit.** `send_file` takes a file on the user's PC by
  its Windows path (`C:\Users\…\film.mp4`), of any size up to 2000 MB (4000 MB with Telegram Premium), with no copy
  into the agent first: Telethon streams it from the PC in parts. Before, every file went through the agent as
  base64 and stopped at 40 MB.
  - The agent's bridge (`harness_mcp.py`) passes such a path on: from the Docker agent, a `C:\…` path it doesn't have;
    from the native agent, any file of its own over 40 MB. Smaller files of the agent's own still go inline.
  - A file over 40 MB uploads in the background: the call answers `uploading=true` at once, the same file to the same
    place isn't sent twice meanwhile, and the chat that asked gets "✅ sent" or "⚠️ couldn't send … : why" (and the
    agent a note for its next turn). The time limit grows with the size; Dictator's log shows each quarter.
  - What a path may be (Telegram gate): the agent's own folders (the native agent's workspace, Chrome's download
    folder) as before; anything else only through the PC file gate (`contracts.PCFiles`, winctl's `FileGate` without
    its size limit: no Windows, Program Files, AppData, .ssh, Dictator's data…). A PC file no tool showed the agent
    asks the user even with Full Access, showing the path and size, and "Always" then covers only that file. This also
    closes an old gap: a call that gave only a path could make Dictator read any file on the PC.
  - `get_mac_file` (copy into the agent) keeps its 40 MB limit; its description and error now point to `send_file`
    with the Windows path. Downloading from Telegram into the agent (`download_media`) and the user's attachments are
    unchanged (40 MB).

## 0.4.0 — 2026-12-04

- **Watches that act.** A Telegram watch can now carry out the user's instructions on each new message by itself,
  not only report: "when someone posts a link in the Docs group, open it in Chrome, download the file and send it back
  as a reply to their message". The agent sets it up with `watch_chat` / `update_automation` and `act=true`; Dictator
  shows the user the full instructions and asks once (also answerable from the phone), and again when an acting
  watch's chat or instructions change (re-checked after the answer, so a change made meanwhile is refused).
  Instructions must be the user's own steps (not the default text), at most 2000 characters. Each run gets the
  message ids, sender ids and links (in the text, text links, URL buttons — `message_json` now returns the hidden
  ones as `links`) and reports what it did. Works with the native agent (the Docker agent can't read Chrome's
  downloads on the PC).
  - What a run may do is scoped to that run (`contracts.ActingScope`: the watched chat, the new messages' ids, the
    links posted in them, when it started); between runs nothing extra is allowed.
  - Chrome (proxy guard): on top of a message-started session's read tools, a run may call the Chrome MCP server
    with an allow-list — `browser_navigate` only to a link posted in its messages (scheme, trailing slash and
    %-escapes aside; never localhost or loopback/link-local addresses; intranet addresses are fine), click, wait,
    snapshot, go back, list/select/close tabs, accept a dialog — and no other arguments (no file names, paths,
    typed text or scripts). No web tools, PC tools, other MCP servers, secrets, plugins, mail, phone, memory writes
    or new automations. Those Chrome steps don't ask each time (the user approved them with acting).
  - Telegram (gate): without asking, only `send_file` into the watched chat, as a reply to one of the run's
    messages, without a caption, whose bytes equal a file Chrome saved in its output folder during the run; it is
    sent with exactly those bytes, under the downloaded file's name. Text messages, reactions and any other file
    still ask, so nothing the model writes leaves unasked; Never rules, Lockdown and blocked chats still win.
  - Chrome now saves downloads and other output files in `~/.dictator-chrome-files`
    (`contracts.browser_download_dir`) and names them by absolute paths (`PLAYWRIGHT_MCP_OUTPUT_DIR`,
    `PLAYWRIGHT_MCP_FILE_PATHS=absolute`, unless the server's own env sets them), so the agent can attach what
    Chrome downloaded — before, the relative `.playwright-mcp\…` path pointed into the agent's workspace.
  - When several message-started sessions run at once, calls without a session header go to the acting run.
    Acting runs go one at a time. The duplicate-file guard now tells replies to different messages apart.
  - A run that fails halfway is not repeated (it may already have sent something); the user gets the error. A run
    that couldn't reach the agent is tried once more, with a note to skip messages it already answered.
  - Scheduled tasks page: acting watches show ⚡ and an "Only report" button turns acting off.
- `contracts.ActingWatches` (`harness.components["automation"].acting_watch(session_key)`).

## 0.3.0 — 2026-12-03

- **In-app updates from GitHub Releases** (`dictator.update`). Dictator checks
  `api.github.com/repos/<repo>/releases/latest` a minute and a half after it starts and every 6 hours (Settings →
  About → Updates: check now, turn automatic checks off). A newer stable release shows an "Update Dictator to x.y.z"
  button under the chat list and a tray message once per version. Updating downloads the release's installer, checks
  its size and SHA-256 against `SHA256SUMS.txt` and the Ed25519 signature of that file (`SHA256SUMS.txt.sig`, by
  the release key in `update/keys.py`; CI signs with the `UPDATE_SIGNING_KEY` secret), then runs Setup in its new update mode: no questions, the data folder and the first install's
  choices are kept, files are replaced only after Dictator has exited, and Dictator is started again — also when the
  update fails (the previous version then keeps running). A declined UAC prompt leaves Dictator running.
- Setup: `/UPDATE=1 /WAITPID= /SIGNAL=` (see the top of `installer/dictator.iss`). Every upgrade now keeps a way
  back: uv and Python are moved aside (and not even downloaded when they are current), the runtime is copied to
  `runtime.old` before uv changes it, and a failed install puts everything back. Setup refuses to go on if Dictator
  is opened again meanwhile, and Dictator (`dictator.app.launch`) doesn't start while Setup runs, except the copy
  Setup starts at the end. The verified installer stays locked against changes until Setup runs, and an elevated
  Setup logs into the program folder. The release workflow updates the test install in place and checks that the
  data folder is untouched; `scripts/release_sign.py` signs the checksums.
- About shows the real version (from `pyproject.toml`; it said 0.1.0).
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
