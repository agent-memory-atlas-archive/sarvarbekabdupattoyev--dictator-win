# 08 — Hermes Agent: architecture, API contract, and a Docker build for Dictator on Windows

Sources read:
- Hermes Agent, `git clone --depth 1` of `main` at `2e00cbf3` (2026-12-02) in
  `D:\Dev\harness\third-party\hermes-agent`. Release tags at the time: latest stable `v0.23.6`
  (`a6d60eda`); Dictator's tested version `v0.22.7` (`b200f5bc`).
- Dictator `D:\Dev\harness\upstream-dictator\Sources\HarnessCore`: `GuestScripts.swift`,
  `AgentLink.swift`, `AgentUpdates.swift`, `HarnessConfig.swift`, `GuestFiles.swift`,
  `Harness+Lifecycle.swift`, `Harness+AgentUpdate.swift`, plus grep hits in the guard/integrity files.
- A real build and run: `D:\Dev\harness\study\hermes-docker\` (Dockerfile, entrypoint.sh, build.log).

Line references like `api_server.py:1545` are into the cloned `main`; the container runs `v0.22.7`, and
section 9 records which parts were confirmed against the running v0.22.7.

---

## 1. What Hermes is, in one screen

Hermes Agent (Nous Research, MIT, Python >= 3.11) is a tool-using agent loop with many front doors:

```
                     +-------------------- one "gateway" process ----------------------+
 Telegram/Discord/.. | platform adapters (gateway/platforms/*.py)                      |
 OpenAI clients ---->| api_server adapter (aiohttp, :8642)  --> AIAgent (agent/, run_agent.py)
 cron (in-process)   | cron scheduler                           |  tools/ (terminal, file, skills,
                     |                                          |   todo, cronjob, memory, browser,
                     |                                          |   code_execution, delegation, MCP..)
                     +------------------------------------------|-----------------------------+
                                                                v
                                    LLM provider (model.provider / base_url / api_key)
 State: $HERMES_HOME (default ~/.hermes): config.yaml, .env, state.db (SQLite: sessions,
 messages, FTS), sessions/, logs/, skills/, memories/, cron/jobs.json, SOUL.md, hermes-agent/ (checkout)
```

- `hermes` = CLI/TUI; `hermes gateway run` = long-running process hosting every enabled platform.
  Dictator only uses the **API server platform** inside the gateway (its Telegram client is Dictator
  itself; the systemd unit description "API server for the Telegram client" refers to that).
- Tools execute **where the gateway runs** (`terminal.backend: local` by default). In a container,
  the container is the sandbox. Hermes logs a warning when the API server binds a non-loopback
  address with the local backend (`api_server.py:3941`) but does not refuse.
- Learning loop: skills under `~/.hermes/skills` (agent can create/patch them; `skills.creation_nudge_interval`),
  memory tool + user profile (Dictator turns both off and supplies its own `memory` MCP server),
  `session_search` over `state.db` FTS5.
- Sub-agents: `delegate_task` (toolset `delegation`), parallel limit `delegation.max_concurrent_children`.
- `execute_code` (toolset `code_execution`): Python scripts that call tools over RPC.

## 2. Install

### 2.1 Official installer (`scripts/install.sh`, 1350 lines)

Stages: `prerequisites repository venv python-deps config products setup gateway complete`.

- prerequisites: needs `git` and `curl`; glibc Node needs `libatomic.so.1` (installed by `pm` via
  `sudo -n` if missing, so install `libatomic1` beforehand in a container).
- repository: clones `https://github.com/NousResearch/hermes-agent.git` into
  `$HERMES_HOME/hermes-agent` (override `--dir`, `HERMES_INSTALL_DIR`, `HERMES_REPO_URL`), checks out
  the stable release (or `--commit SHA`, `--branch`).
- venv / python-deps: `pm` (Hermes's own package manager, `pm/`) fetches a pinned `uv` + Python into
  `~/.hermes/tools`, builds the venv.
- config: creates `~/.hermes/{cron,sessions,logs,pairing,hooks,image_cache,audio_cache,memories,skills}`,
  copies `.env.example` -> `~/.hermes/.env` (0600) and `cli-config.yaml.example` -> `~/.hermes/config.yaml`.
- products: `hermes_cli/source_completion.py` publishes the `hermes` command into `~/.local/bin` and
  builds TUI/web products (pulls Node through `pm`).
- setup / gateway: interactive; skipped by `--non-interactive` (or when there is no `/dev/tty`).
- complete: writes `.hermes-bootstrap-complete`, and `hermes update --set-channel <channel>` when
  `--channel` was given.

Flags (`install.sh --help`): `--channel stable|main`, `--branch`, `--commit SHA`, `--dir`,
`--hermes-home`, `--non-interactive`, `--skip-browser` (no Chromium; remembered by `hermes update`),
`--skip-computer-use` (no cua-driver; remembered), `--include-desktop`, `--verbose`,
`--manifest`/`--stage NAME --json` (stage protocol for Hermes-Setup). Progress lines start with
`→` / `✓` / `⚠` / `✗` (Dictator greps `^(→|✓) ` to report progress).

### 2.2 Official Docker image (`Dockerfile`, 592 lines) — not what we want

Multi-stage, Debian trixie pinned by digest; builds its own SQLite 3.53.4 (Debian's 3.46.1 has the
WAL-reset bug), s6-overlay as PID 1 with supervised services (main hermes, dashboard,
per-profile gateways), Chromium, ffmpeg, ripgrep, Node, TUI/web/desktop-webapp frontends, Matrix/
Google Chat/FAL/documents extras. `HERMES_HOME=/opt/data` (volume), user `hermes` UID 10000,
`ENTRYPOINT entrypoint-dispatch.sh`, `CMD []`; compose runs `command: ["gateway", "run"]`.
`docker-compose.windows.yml` drops `network_mode: host` and uses `${USERPROFILE}/.hermes:/opt/data`.
It is heavy (CI notes 15-45 min builds) and its layout (`/opt/data`, s6) differs from the VM layout
Dictator scripts against (`/home/hermes/.hermes`, `~/.local/bin/hermes`). Published image:
`nousresearch/hermes-agent`.

Our study Dockerfile (section 8) instead runs the same installer with the same flags as the VM.

## 3. Configuration

- Files: `$HERMES_HOME/config.yaml` (YAML, nested) and `$HERMES_HOME/.env` (secrets and every
  UPPER_SNAKE setting). `HERMES_HOME` defaults to `~/.hermes`.
- `hermes config set <dotted.key> <value>` (`hermes_cli/config.py:3142`):
  - UPPER_SNAKE keys (`API_SERVER_KEY`, `API_SERVER_HOST`, ...) always go to `.env`, never config.yaml.
  - Values are auto-coerced (bool/int/float; `[a, b]` lists parse as YAML lists).
  - Credential paths (`model.api_key`, `auxiliary.<task>.api_key`, `delegation.api_key`,
    `providers.<x>.api_key`) are saved to `.env` and config.yaml gets a `${VAR}` reference.
  - Refuses scalar-over-mapping writes and wrong-prefix keys unless `--force`; unknown keys under a
    known section are written with a warning.
  - `hermes config unset <key>` removes a key. `hermes config get` reads.
- Model: `model.provider` (`custom` = any OpenAI-compatible endpoint), `model.base_url`,
  `model.api_key`, `model.default`, `model.context_length`. Auxiliary models per task:
  `auxiliary.<vision|compression|...>.{provider,base_url,api_key,model,context_length}`.
- API server env (`gateway/config_env.py:121`): the platform is enabled **iff** `API_SERVER_KEY` is
  usable (>= 16 chars and not a placeholder, `has_usable_secret`); also `API_SERVER_HOST` (default
  127.0.0.1), `API_SERVER_PORT` (default 8642), `API_SERVER_MODEL_NAME` (default `hermes-agent`),
  `API_SERVER_CORS_ORIGINS`. YAML extras under `platforms.api_server.extra.*`:
  `model_routes.<alias>.{model,provider,base_url,api_key}`, `direct_model_requests`,
  `tool_progress_events` (default true).
- Toolsets per platform: `platform_toolsets.<platform>: [list]` (for us `api_server`). An explicit
  list is authoritative; enabled MCP servers are merged in unless the list is explicitly empty
  (`tools/toolsets.py:928`). `agent.disabled_toolsets` subtracts globally. `hermes tools disable X`.
- Approvals for dangerous commands: `approvals.mode` (`smart` default, `manual`, `off`).

### 3.1 Toolsets (static `TOOLSETS`, `tools/toolsets.py:90`)

| toolset | tools |
|---|---|
| terminal | terminal, process_manage |
| file | read_file, write_file, patch, search_files |
| skills | skills_list, skill_view, skill_manage |
| todo | todo_list |
| cronjob | cronjob_manage |
| memory | memory |
| session_search | session_search |
| web / search | web_search, web_extract / web_search |
| vision | vision_analyze |
| image_gen, tts, video, video_gen | image_generate, text_to_speech, video_analyze, video_generate... |
| browser | browser_exec, browser_cdp, browser_dialog, browser_vault (needs Chromium) |
| computer_use | computer_use (needs cua-driver) |
| code_execution | execute_code |
| delegation | delegate_task |
| clarify | clarify (interactive; not in the API-server composite) |
| connections, kanban, discord... | service/feature specific, several default-off |

Composite `hermes-api-server` = all core tools minus `text_to_speech`, `clarify`, `computer_use`.
Tool search: large tool lists are deferred behind a search tool (`tools.tool_search.defer`,
`listing_max_tokens`, `threshold_pct`).

### 3.2 MCP client

`mcp_servers.<name>` in config.yaml:
- stdio: `command`, `args` (list), `env` (map, `${VAR}` interpolated), `timeout`, `connect_timeout`,
  `supports_parallel_tool_calls`; HTTP: `url`, `headers`; plus `enabled`, OAuth options.
- Tools are exposed to the model as `mcp__<server>__<tool>` (clamped to 64 chars with a hash suffix;
  `tools/mcp/schema.py:163`). Each server also registers a toolset `mcp-<server>`.
- stderr of stdio servers goes to `~/.hermes/logs/mcp-stderr.log`.

## 4. API server contract (port 8642)

Implementation: `gateway/platforms/api_server.py` (+ `api_server_openai_routes.py`, `api_server_runs.py`).
Started by `hermes gateway run` when `API_SERVER_KEY` is set. It **refuses to start** with no key or
a weak key (< 16 chars or placeholder-looking) — even on loopback — and marks the error
non-retryable (`api_server_key_invalid`).

### 4.1 Auth
`Authorization: Bearer <API_SERVER_KEY>` on everything except `GET /health` and `GET /v1/health`.
Failure: 401 OpenAI-style error envelope. `X-Hermes-Session-Id` and `X-Hermes-Session-Key` are
rejected with 403 if no key is configured.

### 4.2 Endpoints (`_http_route_table`, `api_server.py:1545`; all mirrored under `/p/<profile>/...`)

| method | path | notes |
|---|---|---|
| GET | /health, /v1/health | no auth; `{"status":"ok","platform":"hermes-agent","version":...}` |
| GET | /health/detailed | auth; gateway state, readiness, metrics, pid |
| GET | /v1/models | `hermes-agent` (or API_SERVER_MODEL_NAME) + `model_routes` aliases |
| GET | /v1/capabilities | feature flags + endpoint table (machine readable) |
| GET | /api/model/options, /v1/skills, /v1/toolsets | inventories |
| POST | /v1/chat/completions | OpenAI Chat Completions, stream or not (main Dictator path) |
| POST | /v1/responses; GET/DELETE /v1/responses/{id} | OpenAI Responses API |
| POST | /v1/runs; GET /v1/runs/{id}; GET /v1/runs/{id}/events (SSE) | async runs |
| POST | /v1/runs/{id}/stop, /approval, /clarify, /steer, /resolve-unknown | run control |
| GET/POST | /api/sessions; GET/PATCH/DELETE /api/sessions/{id} | session CRUD |
| GET | /api/sessions/{id}/messages | transcript |
| POST | /api/sessions/{id}/fork, /chat, /chat/stream, /model | session-native chat |
| GET/POST/PATCH/DELETE | /api/jobs[/{id}[/pause|resume|run]] | cron jobs |
| POST | /api/platforms/{platform}/events | other platforms' webhooks (own auth) |

### 4.3 Chat completions request
```json
POST /v1/chat/completions
Authorization: Bearer <key>
X-Hermes-Session-Id: dictator-<uuid>          (optional: continue/create this session)
X-Hermes-Session-Key: telegram-chat-<chat>    (optional: conversation/memory scope)
{"model": "hermes-agent" | "<model_routes alias>", "stream": true,
 "messages": [{"role": "user", "content": "..."}]}
```
- Only the **last** user message is the new turn; earlier messages are history. With
  `X-Hermes-Session-Id`, history is loaded from `state.db` and the body's history is ignored, so a
  client sends just the new message (Dictator does exactly that). A `system` message becomes an
  ephemeral system prompt.
- Without the header the session id is derived: `api-` + sha256(`system_prompt + "\n" + first user
  message`)[:16] — Dictator mirrors this in `AgentLink.derivedSessionId`.
- Session ids: <= 256 chars, no CR/LF/NUL, must be path-safe (used in file names). Ids are
  "stable client ids": on compression rotation the server resolves the live tip but keeps echoing
  the id the client sent.
- `model`: an alias in `platforms.api_server.extra.model_routes` switches provider/model for the
  turn; any other name falls back to the default model (unless `direct_model_requests: true`).
- Optional `Idempotency-Key` header (non-stream) replays a finished result.

### 4.4 Non-streaming response
200 `chat.completion` with `choices[0].message.content` (+ `reasoning_content` when present) and
`usage`. Headers: `X-Hermes-Session-Id` (echo), `X-Hermes-Session-Key`; on partial runs
`X-Hermes-Completed: false`, `X-Hermes-Partial`, `X-Hermes-Error`, and a `hermes` extras object.
Hard failure with no text: **502** `{"error": {..., "code": "agent_incomplete", "hermes": {...}}}`.
429-style concurrency limit when too many runs are in flight.

### 4.5 Streaming (SSE, `Content-Type: text/event-stream`)
Frames are `data: <json>\n\n`; named events add an `event: <name>` line before `data:`.
```
data: {"id":"chatcmpl-<29 hex>","object":"chat.completion.chunk",...,"choices":[{"delta":{"role":"assistant"}}]}
event: hermes.status
data: {"kind":"...","text":"..."}                                  (why the stream is quiet: retries, compression...)
data: {...chunk... "delta":{"reasoning_content":"..."}}             (model thinking)
event: hermes.tool.progress
data: {"tool":"terminal","emoji":"💻","label":"ls -la","toolCallId":"call_..","status":"running"}
event: hermes.tool.progress
data: {"tool":"terminal","toolCallId":"call_..","status":"completed"}
event: approval.request
data: {...}                                                         (approvals.mode manual only)
data: {...chunk... "delta":{"content":"partial text"}}
data: {...chunk... "delta":{}, "finish_reason":"stop", "usage":{...}}   (+ "error", "hermes" if not stop)
data: [DONE]
```
- **Tool-call visibility**: tool calls are *not* emitted as OpenAI `tool_calls` deltas (they run
  server-side). Clients see them only as `hermes.tool.progress` events (tool name, emoji,
  human-readable label/preview, call id, running/completed). Tool *results* are not streamed.
  Tools whose name starts with `_` are hidden. `platforms.api_server.extra.tool_progress_events:
  false` suppresses these events for strict OpenAI clients.
- The completion id (`chatcmpl-...`) **doubles as the run id**: `POST /v1/runs/<chatcmpl id>/stop`
  interrupts the turn; `POST /v1/runs/<id>/approval {"choice":"once|session|always|deny"}` answers
  an `approval.request`. Closing the socket also interrupts the agent.
- Session headers are sent with the SSE response head, so the session id is known before the first token.

### 4.6 Sessions
- Stored in `~/.hermes/state.db` (SQLite with FTS5; transcripts also under `~/.hermes/sessions/`).
- `X-Hermes-Session-Key` names a conversation (survives `/new` resets); `X-Hermes-Session-Id`
  names one transcript. `DELETE /api/sessions/{id}` hard-deletes (409 `session_active_turn` when a
  turn is running).
- Context compression rotates to a new child session; client-provided ids keep working.

## 5. How Dictator drives Hermes today (macOS VM)

### 5.1 Provisioning (`GuestScripts.userData`, cloud-init)
1. Debian VM, user `hermes` (home `/home/hermes`), apt `socat curl git ca-certificates libatomic1
   nftables xz-utils unzip` then `build-essential` in the background.
2. opencode: `curl -fsSL https://opencode.ai/install | bash -s -- --no-modify-path` as hermes ->
   `~/.opencode/bin/opencode`, symlinked to `/usr/local/bin/opencode`; config
   `~/.config/opencode/opencode.json` fetched from the host (`GuestFiles.openCodeConfig`: provider
   `harness` via `@ai-sdk/openai-compatible`, `baseURL http://127.0.0.1:8080/llm/v1`, `apiKey
   vm-placeholder`, header `ProxyServer.clientHeader: opencode`, `autoupdate:false`,
   `share:"disabled"`); warm-up `opencode run "reply with ok"` in `~/work`. The agent uses it via its
   terminal (`opencode run "<task>"`, instructions in SOUL.md). Env: `OPENCODE_DISABLE_AUTOUPDATE=1`,
   `OPENCODE_DISABLE_MODELS_FETCH=1`.
3. Hermes: download `https://raw.githubusercontent.com/NousResearch/hermes-agent/<tag>/scripts/install.sh`
   (or `main`), run as hermes:
   `bash /tmp/hermes-install.sh --non-interactive --skip-browser --skip-computer-use --channel stable [--commit <sha>]`
   (`HermesInstaller.arguments`; `--channel main` if `hermesChannel == "main"`; `--commit` only for
   stable with a known release commit), up to 3 attempts. If `~/.local/bin/hermes` is missing it
   links `~/.hermes/hermes-agent/.hermes/bin/hermes`. Copies the pm-installed `uv` to `/usr/local/bin`.
4. Warm-up: `hermes config set API_SERVER_KEY provision-warmup-0123456789`, `timeout 90 hermes gateway
   run`, poll `GET http://127.0.0.1:8642/health` (80 s), then SIGINT, fail on "requirements not met" /
   "Installing Python dependencies failed", `config unset API_SERVER_KEY`.
5. Runs the bootstrap once, enables units, powers off (image is then reused).

Release tracking (`HermesReleases`): GitHub API `releases/latest` (fallback: the releases page
redirect), checked every 24 h; `HermesCompatibility.tested = 0.22.7`. Updates: `git -C
~/.hermes/hermes-agent fetch --force --tags origin main` + the tag's `install.sh` with the same args,
or `hermes update` when no commit is known; probe via `git describe`, `hermes --version`, and the
`mcp_servers:` keys in config.yaml; rollback to a restore point on failure.

### 5.2 Services
- `hermes-gateway.service`: `User=hermes`, `ExecStartPre=/usr/local/bin/harness-bootstrap` (fetches
  and runs `http://127.0.0.1:8080/harness/bootstrap.sh`), `ExecStart=~/.local/bin/hermes gateway run
  --replace`, `Restart=always`, `RestartSec=5`, `RestartPreventExitStatus=78`,
  `TimeoutStartSec=300`, PATH includes `~/.local/bin` and `~/.opencode/bin`.
- `harness-bridge`: `socat TCP-LISTEN:8080,bind=127.0.0.1 -> VSOCK 2:8080` (guest -> host proxy).
- `harness-agent-listener`: `socat VSOCK-LISTEN:8642 -> TCP 127.0.0.1:8642` (host -> API server).
- `harness-journal`: forwards `journalctl -u hermes-gateway` to the host log endpoint.
- `harness-maintenance`: runs a host-offered maintenance script before the gateway.
- Guardian / OOM / egress nftables (per-uid `hermes` redirect to a relay) — VM-specific hardening.

### 5.3 Bootstrap (`GuestScripts.bootstrap`, runs before every gateway start)
Idempotent: each `hermes ...` line is recorded in `~/.harness/configured` with a hash of config.yaml;
lines already applied to an unchanged config are skipped. Keys set:
```
model.provider custom; model.base_url http://127.0.0.1:8080/llm/v1; model.api_key vm-placeholder
model.default <config.model>                       (default anthropic/claude-sonnet-5.5)
auxiliary.vision.{provider custom, base_url, api_key vm-placeholder, model}
auxiliary.compression.{provider custom, base_url, api_key vm-placeholder, model}
model.context_length / auxiliary.compression.context_length  200000 (272000 for chatgpt)
compression.enabled true; compression.threshold 0.25
tools.tool_search.listing_max_tokens 12000; tools.tool_search.threshold_pct 10
tools.tool_search.defer [vision_analyze, image_generate, text_to_speech, web_extract, execute_code,
  delegate_task, patch, skill_manage, session_search, todo_list, process_manage, cronjob_manage, ...]
platform_toolsets.api_server [terminal, file, skills, todo, cronjob, vision, delegation,
  code_execution, web (if internet) (+ computer_use, browser when the plugins are installed)]
delegation.max_concurrent_children 3
platforms.api_server.extra.model_routes.harness-{fast,deep}.{model harness-<lane>, provider custom,
  base_url .../llm/v1}  (api_key unset);  model_overrides.custom.harness-<lane>.context_window 200000
skills.creation_nudge_interval 40; agent.api_max_retries 3 (1 chatgpt); agent.auto_recovery_cycles 5 (0)
API_SERVER_KEY <random per-install key>; API_SERVER_HOST 127.0.0.1; API_SERVER_PORT 8642
approvals.mode off (manual when autoApprove is off)
memory.memory_enabled false; memory.user_profile_enabled false; hermes tools disable memory
mcp_servers.<id>.{command /usr/bin/python3, args [~/.harness/harness_mcp.py, <id>, ...],
  timeout, supports_parallel_tool_calls}  for id in gmail harness mac macmcp media memory phone
  plugins secrets tasks telegram web widgets
mcp_servers.<user server>.{command /bin/bash, args [-c, <launcher sourcing ~/.harness/secrets.env>,
  mcp-<id>, cmd, ...], timeout 120}; retired ones are `config unset`
```
It also fetches from the host proxy: `SOUL.md` -> `~/.hermes/SOUL.md` (Hermes's persona/system file),
`ASSISTANT.md`, `WIDGETS.md`, `PLUGINS.md`, add-on docs, `harness_mcp.py`, `harness_widgets.py` (a
background widget server), `repair_db.py` (state.db repair), `repair_skills.py`, widget bundles,
`opencode.json`, and `secrets.env` (0600). The real LLM key never enters the VM: everything calls
the host proxy at `127.0.0.1:8080/llm/v1` with the placeholder key.

### 5.4 Runtime calls (`AgentLink.swift`)
Raw HTTP/1.1 over the vsock-forwarded socket, `Host: 127.0.0.1:8642`, `Authorization: Bearer <key>`,
`Connection: close`:
- `GET /health` — readiness (10 s) and "is it alive" checks while a turn is quiet.
- `POST /v1/chat/completions` with `{"model": "hermes-agent" | "harness-fast" | "harness-deep",
  "stream": <true when deltas wanted>, "messages": [{"role":"user","content": text}]}` and headers
  `X-Hermes-Session-Key: telegram-chat-<chat>` + `X-Hermes-Session-Id: <stored id or
  dictator-<uuid>>`. Only one user message is ever sent; Dictator prepends notes, memory, plugin
  cards and (for a new session) a Telegram history seed into that text. Text capped at 65 536 scalars.
- It reads the echoed `X-Hermes-Session-Id` (from the head, before the body) and stores it per chat;
  on 404/409 for an existing session it forgets the id.
- SSE parsing: `data:` chunks -> `choices[0].delta.content`; `[DONE]`; `error` objects; the first
  `chatcmpl` id is kept as the run id; named events `hermes.tool.progress` (toolCallId, status,
  tool, emoji, label[:160]) and `hermes.status` (kind, text[:160]) drive progress UI, tool-start/end
  hooks (InjectionGuard, IntegrityWatch). Other named events (e.g. `approval.request`) are ignored.
- `POST /v1/runs/<chatcmpl id>/stop` with `{}` (3 s timeout) to cancel; then it shuts the socket.
- `DELETE /api/sessions/<id>` to drop sessions when a chat is reset (retries later on failure).
- Replies: `MEDIA:` lines are stripped and the agent is asked to send files via `mcp__widgets__send_file`;
  `NO_REPLY` means silent.
- Timeouts: 600 s default read, extended up to 3x while `/health` answers.

### 5.5 Files Dictator watches inside the guest
`~/.hermes/config.yaml`, `.env`, `SOUL.md`, `auth.json`, `cron/jobs.json`, `plugins/`, `hooks/`,
`skills/`, `memories/`, `state.db*`, `logs/*.log` (greps MCP failures after updates), the checkout
`~/.hermes/hermes-agent` and its venv (integrity hash). Tool names it special-cases:
`cronjob_manage`, `skill_manage`, `memory`, `manage_connections`, `session_search`.

## 6. What Dictator relies on (the porting contract)

1. `install.sh` flags and the layout `~/.hermes/hermes-agent`, `~/.local/bin/hermes`, `~/.hermes/tools/uv-*`.
2. `hermes config set/unset`, `hermes tools disable`, `hermes --version`, `hermes gateway run --replace`, `hermes update`.
3. API server enabled by `API_SERVER_KEY`, bound by `API_SERVER_HOST/PORT`, `GET /health` unauthenticated.
4. `/v1/chat/completions` with `X-Hermes-Session-Id`/`-Key`, echo header, SSE format incl.
   `hermes.tool.progress` and `hermes.status`, chatcmpl id as run id, `/v1/runs/{id}/stop`,
   `DELETE /api/sessions/{id}`.
5. `model_routes` aliases `harness-fast`/`harness-deep`; `model.provider custom` against an
   OpenAI-compatible proxy; auxiliary vision/compression routes.
6. `mcp_servers` stdio config and `mcp__<server>__<tool>` names (SOUL.md and Dictator code refer to
   e.g. `mcp__widgets__send_file`, `mcp__memory__remember`, `mcp__macmcp__claude_code`).
7. `SOUL.md` in HERMES_HOME as the agent's standing instructions.

## 7. Windows/Docker port: mapping VM pieces to the container

| VM | Container |
|---|---|
| cloud-init provisioning, image reused | `docker build` (image reused); volume for `/home/hermes` state |
| vsock `harness-agent-listener` (host -> 8642) | `API_SERVER_HOST=0.0.0.0` in the container + `-p 127.0.0.1:8642:8642` |
| vsock `harness-bridge` (guest 127.0.0.1:8080 -> host proxy) | inside the container, `socat TCP-LISTEN:8080,bind=127.0.0.1,fork TCP:host.docker.internal:8080` keeps every hardcoded `http://127.0.0.1:8080` URL (bootstrap, harness_mcp.py, opencode.json, model.base_url) working unchanged; alternative: rewrite `guestProxyURL` to `http://host.docker.internal:8080` |
| systemd `hermes-gateway.service` + `ExecStartPre` bootstrap | entrypoint: run bootstrap, then `exec hermes gateway run --replace`; `docker run --restart unless-stopped` for Restart=always; tini as PID 1 to reap MCP children |
| `harness-journal` | `docker logs -f` (gateway logs to stdout) and `~/.hermes/logs/` |
| `vmRun` shell commands (probe, update, config) | `docker exec -u hermes <c> bash -lc '...'` |
| nftables egress per uid, guardian, OOM tuning | Docker network policy / `--memory`, `--cpus`; egress filtering would need an HTTP proxy or a custom network; not equivalent |
| Hermes update in place + restore point | rebuild the image with a new `HERMES_TAG`/`HERMES_COMMIT` and recreate the container (keep the state volume); in-place `hermes update` also works inside the container |

Notes:
- The host proxy must listen on an address the container can reach (`host.docker.internal` maps to
  the Windows host; on Docker Desktop that reaches services bound to 127.0.0.1 on the host too —
  verify with Dictator's proxy, and keep the proxy key-free as today).
- Keep the API key random and >= 16 chars; the server refuses placeholders.
- Persist `/home/hermes/.hermes` (minus `hermes-agent`, `tools`, `installs`, which belong to the
  image) or the whole home in a named volume; a bind mount from NTFS is slow for SQLite and breaks
  permissions — prefer a named volume.

## 8. The study Dockerfile and how to run it

Files: `D:\Dev\harness\study\hermes-docker\Dockerfile`, `entrypoint.sh`, `build.log`.

TEST_RESULTS_PLACEHOLDER
