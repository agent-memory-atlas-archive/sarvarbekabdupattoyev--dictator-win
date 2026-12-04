# 06 — Plugins, MCP, harness tools, memory, multi-agent and automation

Source: `D:\Dev\harness\upstream-dictator` (Swift, macOS). Scope: `Sources/HarnessCore/{Plugins,PluginManifest,PluginAddons,PluginFailures,PluginInstallProgress,AddonProfiles,Integrations,Harness+DefaultIntegrations,MacMCP,MacMCPImport,MCPRemote}.swift`, `Tools/*.swift`, memory files, automation/agent files, `Google/`, `Phone/`, widgets, `GuestWebPlugin.swift`, `XcodeAutopilot.swift`, `Commands/*.swift`, `plugins/*.md`.

Vocabulary used throughout:

- **Host** = the Mac app (Dictator, internal name AgentHarness/Teleharness). State lives in `~/Library/Application Support/AgentHarness/` (`paths.root`).
- **Guest / VM** = a Debian arm64 VM running the **Hermes agent** (`/home/hermes`, `~/.local/bin/hermes`, NousResearch hermes-agent). The agent API listens on guest port 8642; Hermes reads MCP servers from `hermes config set mcp_servers.<id>.*`.
- **Guest proxy** = `http://127.0.0.1:8080` inside the guest, tunnelled (vsock) to the host `ProxyServer`. Every guest→host call goes through `http://127.0.0.1:8080/harness/...`; the LLM goes through `/llm/v1` (OpenAI-compatible, model routes `harness-fast` / `harness-deep` = `AgentLane`).
- There are **three different "plugin" concepts** — keep them apart when porting:
  1. **Add-ons** (`HarnessPlugin`, Plugins.swift/PluginAddons.swift/DeepMemory.swift/TinyAsrPlugin.swift): heavyweight root-level installs baked into the VM disk (Toolbox, Deep Memory, Whisper, …).
  2. **Integrations / `.md` plugins** (`PluginManifest`, `Integrations`, `plugins/*.md`): Markdown files; `kind: vm` runs a user-level `bash setup` block in the live VM; `kind: mcp` becomes a host-side MCP server preset.
  3. **Hermes plugins** (GuestWebPlugin.swift): Python packages dropped into `~/.hermes/plugins/` (`harness-guard`, `harness-web`, `harness-context`).

---

## 1. Plugin system

### 1.1 The `.md` plugin file format (PluginManifest.swift)

```markdown
---
id: notion                      # ^[a-z0-9][a-z0-9-]{0,31}$ (lowercased)
name: Notion                    # required
summary: One line.              # optional
kind: vm                        # vm (default) | mcp
command: npx -y some-mcp-server # mcp only, required for mcp; split shell-like (quotes honoured)
secrets:                        # indented "NAME: reason" lines; NAME ^[A-Z][A-Z0-9_]{1,63}$
  NOTION_TOKEN: Where to get it (URLs in the reason are auto-opened by `connect`).
commands:                       # optional slash commands, indented "name: prompt"
  notes: Find my Notion pages about {args} and list them with links.
---
# Guide (everything below the front matter except the setup block)
...
## Setup
```bash setup
...idempotent user-level script...
```
```

Parser rules (port exactly):
- Leading blank lines skipped; first line must be `---`, front matter ends at next `---`. CRLF normalised.
- Lines that are blank or start with `#` are ignored inside front matter. `- ` list prefix is stripped. Each line needs `key: value`; values are unquoted if wrapped in matching `"`/`'`.
- A key with an empty value opens a *section* (`secrets` or `commands`); indented lines (space/tab) belong to it. Any other nested key → error "unexpected nested key".
- Command names: leading `/` dropped, lowercased, must match `^[a-z][a-z0-9_]{1,31}$`, must not collide with built-in commands (`ClientServer.commands`), prompt non-empty.
- Setup extraction: first fence line whose backtick run is ≥3 and whose info string is exactly `bash setup`; ends at the next line equal to the same fence; the fence is removed and a preceding `## Setup` heading (skipping blanks) is removed too. Remaining body (trimmed) = guide.
- `kind: vm` requires a non-empty guide; `kind: mcp` requires `command`.
- `PluginCommand.expand(args)`: if prompt contains `{args}` substitute trimmed args; else append `\n\n<args>` when args non-empty.
- `markdown` serialiser regenerates the canonical file (kind only if ≠ vm; args with spaces quoted; setup fence uses ```` ```` ```` if setup contains ```` ``` ````).
- `manifest.integration` (vm → `HarnessIntegration{id,name,summary,secrets,setup,guide,custom}`), `manifest.mcpServer` (mcp → `MacMCPServer{id,name,command=argv[0],args,secrets,setupHint=guide}`).

Libraries:
- **Built-ins**: `plugins/` folder (bundle resources, next to executable, or source tree; must contain README.md). All `*.md` except README, sorted, first id wins.
- **User files**: `<root>/plugins/*.md` (`Integrations.userDirectory`). Cached by a stamp of (name|mtime|size). User files whose id equals a built-in or an MCP preset are ignored.
- **Legacy custom** plugins stored inside `integrations.json` (`Stored{custom:[HarnessIntegration], installed:{id: Date}, declined:[id]?}`), max 40, setup/guide ≤32 KB each; file save limit 64 KB.
- `Integrations.all` = built-in vm plugins + user file vm plugins (custom=true) + stored custom not shadowed by files.
- `Integrations.commands` = slash commands of installed plugins (`/commands` lists them; `/notes budget` sends the expanded prompt to the agent).
- `Integrations.defaults = ["telegram-miniapp"]`: auto-installed by `installDefaultIntegrations()` when internet on, not lockdown, Telegram bot paired with mini-app access; retried each start; `remove` adds the id to `declined` so it stays off.
- `markInstalled(id, true, startedAt)` refuses if the plugin was removed after the install started (race guard via `removedAt`).

### 1.2 Install flow of a `.md` (vm) plugin inside the guest

Two paths, same guest effect:
1. **Agent-initiated** (`mcp__plugins__install_plugin` / `connect`): the guest MCP bridge `harness_mcp.py` (GuestFiles.swift) POSTs `/harness/plugins/install_plugin`; the host returns `{id,name,summary,secrets[{name,reason,stored}],installed,setup,guide,...}` (for `connect` also `opened_in_browser`, `key_links`, `waiting_for_keys`). The bridge then, **in the guest**:
   - `mkdir ~/.harness/plugins/<id>`; writes `GUIDE.md` (guide) and `setup.sh` = `#!/bin/bash\nset -eo pipefail\nexport PATH="$HOME/.local/bin:$PATH"\n<setup>`, chmod 700;
   - runs `bash setup.sh` (cwd = plugin folder, timeout 600 s, output tail 3000 chars);
   - POSTs `/harness/plugins/plugin_installed {id, ok}` → host `markInstalled`;
   - returns `{id, installed, guide: path, missing_secrets, output, next}` ("Ask the user for X with request_secret, then read the guide").
2. **App-initiated** (`Harness.installIntegration`): host sends widget-runner job `plugin_setup {id, setup, guide}` (long-poll queue `/harness/widgets/next?wait=25`, reply `/harness/widgets/result`); `harness_widgets.py::setup_plugin` does the same file writes and run (timeout 600 s, host waits 660 s), then host marks installed.
- Secrets never live in the file: the user enters values in the host app; the guest gets them in `~/.harness/secrets.env` (`export NAME=...`, mode 0600) fetched from `/harness/secrets.env` or pushed by widget job `secrets`. Scripts do `[ -f "$HOME/.harness/secrets.env" ] && . "$HOME/.harness/secrets.env"`. `SecretVault.macOnly` names (e.g. `TGCLOUD_TOKEN`) never reach the VM.
- Removing a plugin only flips state; files in `~/.harness/plugins/<id>` and `~/.local/bin` remain.
- `PLUGINS.md` in the guest = plugins/README.md (format guide for the agent when it writes its own plugin with `create_plugin`).

`connect(service)` resolution (PluginToolHandler): words lowercased, non-alnum → space, stop-words removed (`my the a an to connect use with account app please hook up set setup plugin integration and`); alias table (`email/mail/inbox/google mail→gmail`, `browser/chrome/chromium/web→playwright`, `flyio→fly`, …); then exact id match; then score (name word = 3, summary word >3 chars = 1), unique best wins. Candidates = integrations + Mac MCP presets. Branches: remote MCP app → `connectInBackground` (opens OAuth in browser); `gmail` with Google OAuth configured → Sign in with Google instead of the plugin; Mac preset → tell agent to call `add_mac_server`; vm plugin → request each missing secret (`secrets.request(name, reason, wait:0)`) and auto-open URLs found in reasons (built-ins only; custom plugins only return `key_links`).

### 1.3 Add-ons (`HarnessPlugin`) — VM-level packages

`HarnessPlugin{id,name,summary,detail,capability,symbol,downloadMB,version,minimumMemoryMB,installScript,previousSignatures,aptFirst?,guide,failureLog?,startsRunning?}`.
`signature = first 8 bytes hex of SHA256(String(version)+installScript)`; installed record in `plugins.json` = `{id: {version, installedAt, signature, diskOnly?}}`; `isCurrent` if signature equals current or in `previousSignatures`.

`HarnessPlugins.all = [toolbox, memory, whisper, speech, office, devkit, browser, search, desktop, tinyasr]`; `defaults = [toolbox, memory]` (installed in the background on a running VM when internet is on).

| id | name | what it installs (root, in VM) | notes |
|---|---|---|---|
| toolbox | Toolbox | apt: python-is-python3 pip venv requests bs4 lxml html5lib pil numpy pandas matplotlib yaml openpyxl docx pypdf dateutil tz markdown jq ripgrep fd-find sqlite3 ffmpeg imagemagick poppler-utils tesseract(eng,rus) zip p7zip file bc less tree rsync fonts-dejavu-core; pip yt-dlp markdownify; `/etc/pip.conf break-system-packages=true` | 350 MB; extras from `toolbox.json {apt,pip}` added by `install_packages` (names validated by regex). Per-package fallback install, reports missing. |
| memory | Deep Memory | PostgreSQL + pgvector, user `hindsight`, venv `/opt/harness-hindsight` with `hindsight-api-slim[local-onnx]==1.1.0` + flashrank + `openai<3` (via uv, 3 attempts, stall 90 s), models copied from host, systemd `harness-hindsight` (MemoryMax 3G) + vsock listener on 8888 | v4, ≥4 GB RAM, see §4.4 |
| whisper | Whisper | venv `/opt/harness-whisper`, faster-whisper `base` int8, HTTP server 127.0.0.1:8643 (`/health`, `POST /transcribe?languages=a,b` raw audio ≤25 MB → `{text,language}`), systemd unit (User=nobody, MemoryMax 1200M) + `socat VSOCK-LISTEN:8643` | voice messages transcribed; boot script refreshes server.py |
| speech | Voice Replies | Piper TTS venv `/opt/harness-voice`, `/usr/local/bin/speak [-l lang] [-v voice] [-o out.ogg] [-s speed] text` → ogg/opus 32k via ffmpeg; voices en,ru,uk,de,es,fr,it,pt,pl,tr,nl,zh (en/ru preloaded, others downloaded from HF rhasspy/piper-voices) | guide tells agent: speak → `send_file voice:true` → reply `NO_REPLY` |
| office | Office | LibreOffice headless (writer/calc/impress/draw nogui) + MS-metric fonts + python-pptx/docx/openpyxl; tested conversion | guide: convert to PDF, render pages with pdftoppm and self-check with vision |
| devkit | Developer Kit | git gh nodejs npm build-essential pkg-config python3-dev cmake unzip curl + uv; npm prefix ~/.local | guide: GH_TOKEN via request_secret |
| browser | Web Browser | chromium + playwright (pip) + `/usr/local/bin/webpage url [--text|--links|--html P|--screenshot P [--full]|--pdf P|--mobile|--wait ms]`; tries `hermes pm install chromium` to enable Hermes browser tools (marker `/var/lib/harness/browser-tool`) | |
| search | File Search | venv `/opt/harness-search` fastembed+numpy; model `paraphrase-multilingual-MiniLM-L12-v2` (fallback `bge-small-en-v1.5`); `/usr/local/bin/docsearch index|query|status|forget`, SQLite `~/.harness/search/index.sqlite`, chunk 1200 chars / overlap 150, ≤3000 chunks/file, ≤30 MB/file, cosine + 0.08×keyword bonus, ≤2 hits per file | supports txt/md/code/html/pdf(pdftotext)/docx/pptx/xlsx/odt/epub |
| desktop | Desktop | XFCE + lightdm autologin hermes + chromium + xdotool/wmctrl/scrot/xclip, 1440×900, switches GRUB to generic arm64 kernel, `hermes computer-use install` | VM GUI; Mac-VM specific (kernel switch) |
| tinyasr | tinyasr | builds github.com/dkaraush/tinyasr (pinned commit, Rust) models en-ru-uk, port 8644 | Russian/Ukrainian live dictation |

Install mechanics (Plugins.swift):
- **Maintenance install** (`installPlugin`): agent must be stopped; boots a maintenance VM on `base.raw` (+`disk.raw`) with `maintenanceScript(for:)`: wait for network (DNS `deb.debian.org`; if absent writes a temporary systemd-networkd DHCP file and waits 60 s), `apt-get update`, dpkg `force-unsafe-io`, run installScript, touch `/var/lib/harness/addons/<id>`, report `GuestScripts.provisionSucceeded <ids>` / `provisionFailed`, `sync; poweroff`. Progress lines `plugin <id>: HARNESS_PROGRESS stage=<s> bytes=<n> total=<n>` (stages waiting/stopping/preparing/booting/network/installing/environment/pip/model/service/restarting/done/failed/cancelled) parsed by PluginInstallProgress.
- **Together** (`setupScript(together:)`): first-run setup installs several in parallel; toolbox ordered last; `apt-get` wrapped in `flock /run/harness-apt.lock`; optional `aptFirst` snippets run serially first.
- **Background** (`backgroundScript` + `backgroundLauncher`): on the live VM via `systemd-run --unit=harness-background -p Nice=10 -p RuntimeMaxSec=3600`; skips ids whose `/var/lib/harness/defaults/<id>` holds the current signature; waits ≤300 s for agent health, ≤120 s for network; writes markers; runs `startsRunning` (e.g. start hindsight); failures → `/run/harness-background-failed-<id>`.
- **PluginFailures** (keyed by signature): retry after 1 h then 6 h, give up after 3 failures. **PendingDiskPlugins**: 3 attempts.
- `bootScript(internet, whisper, desktop)` = DHCP enable + egress + guardian + disk fsck/dmesg watch + zram swap (`GuestMemory.zramScript`: zram = 50% RAM, zstd, swappiness 100) + health + gateway timeout + memory tuning (+desktop/whisper refresh).

### 1.4 Add-on profiles (AddonProfiles.swift) — onboarding presets

`apple`(xcode, devkit, github, sentry, files; detects Xcode), `web`(devkit, browser, playwright, github, vercel, supabase; VS Code/Cursor/Zed/WebStorm), `backend`(devkit, github, sentry, cloudflare, fly, railway, render, tunnel), `design`(figma, canva, browser, blender, webflow), `writer`(office, notion, browser, x, bluesky, youtube), `research`(search, pdf, office, browser, youtube, huggingface), `data`(devkit, office, supabase, airtable, huggingface), `manager`(gmail, calendar, linear, notion, slack, atlassian, granola), `everyday`(whisper, speech, calendar, todoist, weather, pdf). `detected()` scans `/Applications` and `~/Applications` for `<App>.app`.

### 1.5 Bundled `.md` plugins (`plugins/`)

| id | kind | needs | what / Mac-specific? |
|---|---|---|---|
| blender | mcp | `uvx blender-mcp`, uv + Blender add-on | 3D scenes in host Blender. Portable (Blender/uv exist on Windows). |
| bluesky | vm | BLUESKY_HANDLE, BLUESKY_APP_PASSWORD; `/bsky` | python CLI timeline/search/post. Portable. |
| calendar | vm | CALENDAR_ICS_URL | read-only iCal agenda/free-busy (expands daily/weekly RRULE). Portable. |
| discord | vm | DISCORD_BOT_TOKEN | read channels/post via bot. Portable. |
| files | mcp | Node; `npx -y @modelcontextprotocol/server-filesystem ~/Documents/Agent` | share one host folder. Portable (path). |
| fly | vm | FLY_API_TOKEN | flyctl deploys. Portable. |
| github | vm | GITHUB_TOKEN | git credential helper + `github-api METHOD PATH`; downloads gh 2.63.2 linux. Portable. |
| gmail | vm | GMAIL_ADDRESS, GMAIL_APP_PASSWORD | IMAP/SMTP `gmail list/read/send`. Portable (superseded by OAuth Gmail tools when configured). |
| hackernews | vm | none; `/hn` | HN API. Portable. |
| linear | vm | LINEAR_API_KEY | GraphQL CLI. Portable. |
| mac-apps | mcp | built-in `teleharness mac-control-mcp` (agent-desktop by Vercel Labs) | **Mac-only**: Accessibility tree inspect/operate; the only MCP on by default. |
| mastodon | vm | MASTODON_URL, MASTODON_TOKEN; `/masto` | Portable. |
| notion | vm | NOTION_TOKEN | REST wrapper. Portable (also a remote MCP preset). |
| pdf | vm | none | `mkpdf in.md|html out.pdf [title]` (fpdf2+markdown venv). Portable. |
| playwright | mcp | Node; `npx -y @playwright/mcp@latest` | Chromium window on host. Portable. |
| railway | vm | RAILWAY_TOKEN | railway CLI. Portable. |
| reddit | vm | REDDIT_CLIENT_ID/SECRET; `/reddit` | official API app-only. Portable. |
| render | vm | RENDER_API_KEY | Render API. Portable. |
| slack | vm | SLACK_BOT_TOKEN | read/post. Portable. |
| supabase | vm | SUPABASE_ACCESS_TOKEN | supabase CLI. Portable. |
| telegram-miniapp | vm | TGCLOUD_TOKEN (host-only secret) | 1625-line plugin: `tgapp new/check/deploy/status/list`, Node install, deploys through host `/harness/tgcloud`; default integration once bot paired. Portable (guest-side), host proxy needed. |
| todoist | vm | TODOIST_TOKEN | Portable. |
| tunnel | vm | none | cloudflared quick tunnel `quick-tunnel PORT|list|stop`. Portable. |
| vercel | vm | VERCEL_TOKEN | vercel CLI. Portable. |
| weather | vm | none; `/weather` | Open-Meteo geocode+forecast JSON. Portable. |
| x | vm | X_API_KEY/SECRET, X_ACCESS_TOKEN/SECRET | OAuth1 CLI. Portable. |
| xcode | mcp | `xcrun mcpbridge`, Xcode 26.3+ with MCP enabled | **Mac-only** (drop on Windows). |
| youtube | vm | none (uses toolbox yt-dlp); `/yt` | search/info/transcript/channel. Portable. |

All vm helper scripts install into `~/.local/bin` using heredoc marker `HARNESS_PLUGIN_HELPER`; tests run `bash -n` on setup and write helpers into a temp home.

---

## 2. MCP

### 2.1 Guest-side MCP (inside the VM)

- **Harness services as MCP servers**: for every `ToolCatalog.services` id (`telegram, mac, secrets, tasks, widgets, plugins, macmcp, harness, memory, web, media, gmail, phone`) the bootstrap runs `hermes config set mcp_servers.<id>.command /usr/bin/python3`, `args ["/home/hermes/.harness/harness_mcp.py", "<id>", ("parallel" | "parallel=a,b" "wait=N")]`, `timeout <service.timeout>`, `supports_parallel_tool_calls`. Tools appear to the model as `mcp__<service>__<tool>`.
- `harness_mcp.py` (stdio MCP server in Python) gets the tool list from `GET /harness/tools/<service>` (`{tools, instructions}`; 5 retries) and forwards each call as `POST /harness/<service>/<tool>` with JSON args → `{ok, result|error, fence?}`. Before forwarding it does guest-local work: attaches widget sources/bundles (tar.gz ≤4 MB, `widget.loom` ≤64 KB), base64-encodes files for `send_file` (≤40 MB; voice → ffmpeg waveform 100×5-bit + duration), `show_review` images, `generate_image` inputs (≤4 images, ≤20 MB), chunked uploads (`video_chunk`, 16 MB chunks, ≤200 MB), saves downloads to `~/downloads`/`~/mac-files` with unique names, `open_attachment` → `/harness/uploads/<up_id>` → `~/uploads`, the plugin install runner (§1.2), and writes `secrets.env` when replies carry `env`.
- `ToolService.serialWait = max(10, timeout-190)`: non-parallel tools wait for confirmation windows (longest confirmation 190 s).
- **User VM MCP servers** (`HarnessConfig.vmServers[{id, command, args, secrets}]`, tools `add_vm_server/remove_vm_server/list_vm_servers`): configured as `command /bin/bash args ["-c", launcher, "mcp-<id>", command, ...args]`, timeout 120. Launcher sources `~/.harness/secrets.env` (all, or only `grep -E '^export (A|B)='` the named secrets). Ids colliding with service ids are rejected; removed ids are `hermes config unset`. Agent restarts after the current reply.
- Hermes plugins dropped into `~/.hermes/plugins/` (sha256-checked): `harness-guard` (pre_tool_call hook → `POST /harness/builtin {tool,args,session_id,...}`; blocks unless `{allow:true}`; read-only built-ins allowed if host unreachable; hook timeout 210 s), `harness-context` (llm_request middleware compacting history, `request_context.py`), `harness-web` (only with internet: web search provider "harness" → `/harness/web/web_search|web_fetch`, wraps text in `<data_FENCE>` tags).

### 2.2 Host-side MCP servers (MacMCP.swift) — "Mac servers"

Model `MacMCPServer{id, name, command, args, url?, env{}, secrets[], enabled, rules{tool: allow|confirm|deny}, setupHint}`; stored in `mcp.json` as `{servers:[...], builtIns:[ids offered]}`; max 20; id `^[a-z0-9][a-z0-9-]{0,31}$`; url must be https (or http on 127.0.0.1/localhost).
- Presets = built-in `.md` with `kind: mcp` + `RemoteMCPApp.catalog` + user `.md` mcp files. `onByDefault = ["mac-apps"]` (added once, tracked in `builtIns`).
- **Launch** (`client(for:)`): stdio via `MCPStdioClient` (`/usr/bin/env <cmd> args`, cwd = home). Environment = process env + PATH prefixed with `/opt/homebrew/bin, /usr/local/bin, ~/.local/bin, ~/.cargo/bin` + `MacRuntimes` bins (`MacRuntimes.ensure` can auto-provision node/uv) + `server.env` + named secrets (except mac-only). Args `~`/`~/x` expanded. Protocol `2024-11-05`: `initialize {protocolVersion, capabilities:{}, clientInfo:{name:"agent-harness"}}` then `notifications/initialized`; `tools/list`; `tools/call` (timeout 300 s; progress via `_meta.progressToken` and `notifications/progress`/log messages). Stops silent servers. Missing-program hints for npx/node/npm (install Node) and uvx/uv.
- Failure backoff: `min(600, 15·2^(failures-1))` s; generation counters drop stale starts when the config changed meanwhile.
- **Approval/gating** (`call(server:tool:arguments:)`): rule `deny` → refused; `mac-apps` (except `get_mac_guide`) requires Accessibility permission (asks once, opens System Settings); rule `confirm` (the default for every tool) → `confirm(MacConfirmation(script:"mcp:<server>.<tool>", title:"<Name>: <tool>", text: args JSON ≤600 chars))` modal on the Mac; "Always allow" (`alwaysAllow`) rewrites the rule to `allow`. `MacMCPTool.looksSafe` regex marks read-only-looking names (Get/List/Read/Search/... and Xcode read tools) for UI defaults. Results truncated to 60 000 chars; arguments+result texts are remembered by `MacFileGate` so `get_mac_file` on a path the tool mentioned skips the confirm.
- **Proxy to the guest**: service `macmcp` → `list_mac_tools` (catalog of enabled servers with tools minus denied, each with `rule`), `call_mac_tool(server, tool, arguments)`, `get_mac_file(path)` (base64 copy into `~/mac-files`, confirm unless mentioned), `render_on_mac`, `mac_render_status`, `claude_code*`. Agent-side additions go through `harness.add_mac_server` (user approves on Mac), `set_mac_server_enabled`, `set_mac_tool_rule` (loosening asks), `remove_mac_server`.
- Accessibility-server calls get an injected `_agent {id,label}` argument (caller chat) used to colour the on-screen agent cursor (CursorAgents.swift: up to 6 colours `#2AABEE #A06BF5 #F59E0B #22C55E #F43F5E #14B8A6`, active window 120 s, labels when >1 active, args `--agent-id --size 0.7 --fill --rim #FFFFFF --accent [--label --max-words 4]`). This is "cursor" = pointer overlay, not the Cursor IDE.
- **Built-in mac-control MCP** (`teleharness mac-control-mcp`, MacControl.swift): tools `get_mac_guide(topic)`, `inspect_mac_apps(args[])` (read-only agent-desktop: snapshot/find/get/is), `operate_mac_apps(args[], stdin?)` (click/type/set-value/select/toggle/scroll/press/launch/close-app/window/clipboard/notifications). Wraps the vendored agent-desktop CLI.
- **XcodeAutopilot**: for server id `xcode` (or `xcrun mcpbridge`), when a call fails with "isn't approved to use Xcode", it reads the open workspace path via AppleScript and calls `XcodeOpenWorkspace(path)` so Xcode prompts the user, then retries; maps "hasResolvedInitialRunDestination" timeouts to success.

### 2.3 Remote MCP (MCPRemote.swift)

- `MCPHTTPClient` (Streamable HTTP, protocol `2025-06-18`): POST JSON-RPC with `Accept: application/json, text/event-stream`, `Mcp-Session-Id` captured on initialize, `MCP-Protocol-Version` header after init, Bearer token; 401 → refresh token and retry once → still 401 → `MCPSignInNeeded(WWW-Authenticate)`; 404 → re-initialize once; SSE responses scanned for the matching id; `tools/list` paginated (≤500 tools, ≤50 pages); DELETE session on stop.
- **OAuth** (`MCPOAuth.signIn`): discovery from `resource_metadata` in the challenge or `/.well-known/oauth-protected-resource[/path]` → authorization server → `/.well-known/oauth-authorization-server|openid-configuration` (with/without path suffix). Dynamic client registration (`client_name: Dictator`, native, `token_endpoint_auth_method: none`, grant types code+refresh, redirect = loopback `http://127.0.0.1:<port>/callback`). PKCE S256 (32 random bytes), `state` = verifier prefix 16, `resource` param, scopes from challenge or `scopes_supported`. Browser opened; waits 300 s; exchange code → `MCPOAuthTokens{accessToken, refreshToken, expiresAt, tokenEndpoint, clientId, clientSecret, resource}`; expired = <60 s left. Refresh throttled (≥10 s since last refresh, 60 s after a failure); `invalid_grant/invalid_client/unauthorized_client` clears tokens.
- Tokens: one JSON dict `{serverId: tokens}` in the Keychain account `.mcp` (`MCPTokenStore`; unreadable blobs kept under `mcp-unreadable`). Moving a server URL drops its tokens.
- `RemoteMCPApp.catalog` (one-click online apps): notion `https://mcp.notion.com/mcp`, linear `https://mcp.linear.app/mcp`, todoist `https://ai.todoist.net/mcp`, airtable `https://mcp.airtable.com/mcp`, monday `https://mcp.monday.com/mcp`, atlassian `https://mcp.atlassian.com/v1/mcp`, granola `https://mcp.granola.ai/mcp`, canva `https://mcp.canva.com/mcp`, figma `http://127.0.0.1:3845/mcp` (Figma desktop Dev Mode; old `mcp.figma.com` migrated), intercom, stripe `https://mcp.stripe.com`, paypal, vercel `https://mcp.vercel.com`, supabase, sentry `https://mcp.sentry.dev/mcp`, cloudflare, webflow, huggingface `https://huggingface.co/mcp`.

### 2.4 Import from Claude Desktop / other clients (MacMCPImport.swift)

Paste-parser (no file auto-import) accepting:
- **JSON**: the text, or wrapped in `{}`; finds a server under `mcpServers | servers | mcp_servers | context_servers | mcp` or any key whose object has `command|url|serverUrl|httpUrl|uri` — i.e. `claude_desktop_config.json`, Cursor `mcp.json`, VS Code `servers`, Zed `context_servers`. `env` values stringified; `command` with spaces and no args is shell-split.
- **URL** `http(s)://...` → remote server.
- **Command line** (optional `$ `, `env`, leading `KEY=VAL` assignments) → stdio.
- `/mcp add <id> [name] [command...]` (preset id or custom).
- `claude|codex|gemini|cursor-agent|amp|qwen mcp add [flags] <name> [--] <cmd...>` and `mcp add-json <name> '<json>'`; flags `-e/--env K=V`, `--url`, value flags skipped (`-t -s -H --header --timeout --include-tools ...`).
- `suggestedName`: given name, preset id, URL host minus `www mcp api com app io dev ai net org`, or package name from runner commands (`npx uvx bunx pnpx pipx uv pnpm yarn bun node python deno docker xcrun env`; strips `@scope/`, `@version`, `mcp-server-`/`server-`/`mcp-` prefixes and `-mcp-server`/`-mcp`/`-server`/`.py`/`.js` suffixes; `xcrun mcpbridge` → Xcode).
- Separately (DictatorSetup/DictatorGuide.swift) Dictator itself can be registered **as** an MCP server in other clients: `claude mcp add dictator <exe> mcp`, an `mcpServers` JSON block, or Codex TOML.

---

## 3. Harness tools exposed to the agent

`ToolCatalog.tool(name, desc, props, required)` prefixes the description with a compact signature `(req*, opt, …)` ≤60 chars. `ToolRouter.call` → lockdown policy check → `InjectionGuard` (session taint, scoped calls, redirect gates for web fetch, fencing of outside data, provenance `_source` for memory) → handler. Host-only parameters stripped from agent input: tainted/said/source markers, `_host`, `_redirect_gate`. Replies `{ok:true,result}` / `{ok:false,error}`.

### GmailTools.swift — service `gmail` (timeout 400, parallel: search, read)
- `search(query, limit)` Gmail syntax → `[{id, thread_id, from, to, subject, date, snippet, unread}]` newest first.
- `read(id, thread?)` message or whole thread as plain text (≤20 000 chars), attachments listed.
- `draft(body*, to, cc, subject, reply_to, draft_id)` create/update draft; reply_to sets thread/subject/recipients.
- `send(body*, to, cc, bcc, subject, reply_to)` — always a Mac confirm (`gmail-send`) showing the composed preview.
- `modify(id*, action: read|unread|archive|inbox|star|unstar|trash, add_labels[], remove_labels[])` — trash asks first.
Backend GmailAPI `https://gmail.googleapis.com/gmail/v1/users/me`, scopes gmail.readonly/send/compose/modify, 6 parallel fetches.

### HarnessTools.swift — service `harness` (timeout 330) + MiniAppTools
- `expand_history(ref*)` restore a folded conversation part.
- `status()` model/effort/provider, requests today vs limit, internet, VM resources, plugins, Mac servers, agents, automations.
- `list_models()`; `set_model(model, effort, priority)` global model/effort switch.
- `set_daily_limit(limit*)` request cap (raise/remove asks on Mac).
- `set_vm_resources(cpus, memory_gb, disk_gb)` (disk grow-only, asks; VM restarts after reply).
- `set_internet(enabled*)` (enabling asks; VM restarts).
- `install_packages(apt[], pip[])` bake into base snapshot via toolbox extras (VM restarts).
- `add_mac_server(id*, name, command, url, secrets[])`, `remove_mac_server(id*)`, `set_mac_server_enabled(id*, enabled*)`, `set_mac_tool_rule(server*, tool*, rule*)`.
- `add_vm_server(id*, command*, args[], secrets[])`, `remove_vm_server(id*)`, `list_vm_servers()`.
- `telegram_permissions()`, `set_telegram_permission(action*, rule*)`, `block_chat(chat*, blocked)`, `set_full_access(enabled*)`.
- `set_auto_approve(enabled*)` VM command approvals.
- `mac_script_rules()`, `set_mac_script_rule(script*, rule*)`.
- `show_window(section*: overview|plugins|model|telegram|mac|secrets|memory|activity)`; `recent_log(lines, filter)`.
- Mini-app tools (same service): `bot_mini_app()`, `mini_app_files(spec_json*)` (host generates all server code from tables.json), `set_bot_menu_app(url*, text)`, `reset_bot_menu_app()`, `confirm_serverless_ready()`, `restore_bot_polling()`.
Rule: anything loosening security or raising spend asks on the Mac; tightening is immediate.

### MediaTools.swift / MediaWorker.swift / OnDeviceAI.swift — service `media` (Mac on-device AI; separate `media-worker` subprocess, idle-exit 60 s)
- `analyze_image(images[]*)` Vision: OCR in reading order, barcodes/QR, labels, faces/people/animals, document outline, colours; boxes as top-left fractions (≤40 MP, side ≤16 384, ≤20 MB).
- `analyze_video(path*, frames, language, transcribe)` AVFoundation metadata + evenly spaced frames with labels/OCR + speech (≤200 MB, uploaded in 32 MB chunks).
- `transcribe_audio(path*, language)` Speech framework with timestamps.
- `analyze_text(text*)` NaturalLanguage: language, entities, sentiment −1..1.
- `translate(text*, to*, from)` Apple Translation (offline packs).
- `ask_on_device(prompt*, context)` Apple Intelligence foundation model.

### MemoryTools.swift — service `memory` (timeout 220)
- `remember(text*, kind)` kinds profile|preference|person|project|routine|fact; dedupes.
- `recall(query, limit 1..50 def 10)` → `{memories[+relevance], conversations (3 turns, 800 chars each), search: "meaning and words"|"words only", learned[] (deep memory, maxTokens=min(limit,20)·120), learned_error/status}`.
- `update_memory(id*, text, kind)`, `forget(id*)`, `list_memory(kind)`, `review_memory()` (runs daily review now), `reflect_memory(question*)` (Hindsight `/reflect`, needs deep memory).
Every mutating call schedules a deep-memory sync.

### MiniAppTools.swift — see harness service above (Telegram Serverless mini apps; webhook reclaim verifies polling within 15 s).

### PhoneTools.swift — service `phone`
- `call(to*, goal*, caller_name, first_sentence, language, voice, max_minutes, wait=true)` AI voice call that discloses it is an AI assistant; returns status/minutes/answered-by/summary/transcript, or `call_id` if `wait:false`.
- `status(call_id*)`, `transcript(call_id*)`, `hang_up(call_id*)`.

### PluginTools.swift — services `widgets` (timeout 60), `plugins` (timeout 700), `macmcp` (timeout 330)
- widgets: `send_widget(name*, state, width, height, caption)` (Loom widget or `assistant.<project>`; 5 failed checks → give up), `check_widget(name*)`, `preview_widget(name*, state, width, dark, actions[])` (PNG + tree), `widget_docs(query*)`, `show_table(rows*, title, columns, note)` (≤300 rows), `show_review(title, to, text, image, file, note, actions[{label,message}])` approval card (default buttons Send / Try again / More), `send_file(path*, caption, voice)` (≤40 MB; images as photos, usdz/obj/stl/ply as 3D, ogg voice notes).
- plugins: `connect(service*)`, `list_plugins()` (+`mac_servers` presets with connected flag), `install_plugin(id*)`, `create_plugin(markdown | id,name,summary,setup,guide,secrets[])`, `export_plugin(id*)`, `remove_plugin(id*)`; internal `plugin_installed(id, ok)`.
- macmcp: `list_mac_tools()`, `call_mac_tool(server*, tool*, arguments)`, `get_mac_file(path*)`, `render_on_mac(path*, engine, samples, width, height, frame, camera, format)` (Blender .blend/.py rendered with Metal GPU on the host), `mac_render_status(job*)` (waits ≤4.5 min), `claude_code(task*, folder, session)`, `claude_code_status(job*)`, `claude_code_stop(job*)`.

### SecretTools.swift — service `secrets`
- `request_secret(name*, reason*)` user types the value in the host app (agent never sees it) → `secrets.env` updated; `list_secrets()` names only; `remove_secret(name*)`.

### TaskTools.swift — service `tasks` (timeout 330; parallel: ask_agent(s), delegate_to_agent, list_*, mission_list/get)
Background tasks:
- `start_background_task(title*, prompt*)` — separate agent session with the same tools but none of the conversation; report posted to the chat when done.
- `list_background_tasks()` — status (running/finished/failed), running time, report.
Automations (instead of cron/sleep loops):
- `watch_chat(chat*, title, instructions, every_minutes, agent)` — periodic read of a Telegram chat; separate session decides whether it matters.
- `schedule_task(title*, prompt*, at, in_minutes, every_minutes, agent)` — one-shot or repeating prompt in its own session.
- `list_automations()`, `update_automation(id*, title, prompt, every_minutes, at, chat)`, `pause_automation(id*, paused*)`, `remove_automation(id*)`.
Timers:
- `set_timer(seconds*, message*)` — exact-time message, nothing runs at ring time; `list_timers()`; `cancel_timer(id*)`.
Custom agents:
- `create_agent(name*, instructions*, speed: auto|fast|deep)`, `list_agents()`, `update_agent(agent*, name, instructions, speed)`, `remove_agent(agent*)` (also removes its automations/loops/hooks/goals).
- `ask_agent(agent*, message*, from)` — synchronous answer, shares the agent's chat memory.
- `ask_agents(questions[{agent,message}]*, from)` — ≤5 in parallel.
- `delegate_to_agent(agent*, task*, title, wake, from)` — background job in the agent's role; result returns to this chat.
Groups:
- `create_group(name*, members[]*, discuss, summary)`, `list_groups()`, `update_group(group*, name, members, discuss, summary)`, `remove_group(group*)`.
Chat ties:
- `add_agent_to_chat(agent*, chat*)`, `remove_agent_from_chat(agent*, chat*)`.
Hooks:
- `create_hook(event, instructions, agent, chats[], title)`, `list_hooks()`, `pause_hook(id*, paused*)`, `update_hook(id*, title, instructions, chats[])`, `remove_hook(id*)`.
Missions:
- `mission_create(title*, goal*, kind, autonomy: draft|send, rules, budget, deadline)`.
- `mission_list(status)`, `mission_get(id*)` (full mission + safety rules).
- `mission_update(id*, status, note, goal, rules, budget, autonomy, deadline)`.
- `mission_contact(id*, name*, channel, address, status, note, offer, contacted, follow_up_minutes, follow_up)`.
Loops:
- `loop_next(delay_seconds 60..3600, reason, stop, quiet)` (ChatLoops.loopTools; only valid inside a `/loop` run).
Limits: ask depth ≤3, fan-out ≤5, open asks ≤12; an "automatic run" marker is added when invoked from a hook/automation (the text may come from third parties, so InjectionGuard treats the session as tainted).

### TelegramTools.swift — services `telegram` and `mac` (covered by the Telegram study; skim)
- `telegram`: `TelegramCatalog.mcpTools` (read_messages, search_messages, list_chats, unread_chats, chat_info, chat_members, batch, …) + `open_attachment(id*)`; forwarded to `ActionBroker` (Telegram for macOS app) under the user's permission policy.
- `mac`: `MacScripts.tools` approved AppleScript actions: `open_link(url)`, `show_notification(title,text)`, `set_volume(level)`, `add_reminder`, `create_note`, `today_events`.

### WebTools.swift — service `web` (timeout 200, parallel)
- `web_search(query*, max_results 1..20 def 8, region)` DuckDuckGo HTML (`html.duckduckgo.com/html/` POST, ≥0.8 s spacing) → fallback Bing HTML scrape.
- `web_fetch(url*, max_chars 500..60000 def 12000, offset, links)` public hosts only (private IPs refused), clean text extraction, Telegram `t.me/...` posts, 8 MB page limit, redirect gate for tainted sessions.
- `web_download(url*)` ≤40 MB into `~/downloads`.
- `generate_image(prompt*, images[], size, quality, background)` via the provider's OpenAI-compatible images endpoint.

### ToolSchemas.swift — schema relaxation (aliases `tool/tool_name`, `args/params/parameters/input`, strips `mcp__telegram__` prefixes, fits bounds) so loosely formed calls still validate.

---

## 4. Memory

### 4.1 `memory.json` (UserMemory.swift)

```json
{ "items": [ {"id":1,"text":"…","kind":"profile|preference|person|project|routine|fact",
              "source":"chat|command|daily review|<agent source>","created":ISO,"updated":ISO,"uses":0} ],
  "turns": [ {"chat":"<chat key>","user":"≤2000 chars","reply":"≤2000 chars","date":ISO} ],
  "lastReflection": ISO|null, "nextId": 2 }
```
Constants: `maxItems 400` (evict non-profile item with lowest (uses, updated)), `maxTextLength 500`, reject runs of ≥12 digits (ignoring spaces/dashes) as secrets, `cardLimit 1200` bytes, `maxTurns 1500`, `reflectEvery 20 h`, `reflectAfterTurns 6`, save debounce 2 s, atomic write.
- **Dedupe on remember**: normalised text (lowercase, non-alnum→space, collapse) equal, or existing normalised length >12 and contained in the new one → update in place.
- **Turns recorded** after each answered turn (`link.onTurn`), stripping harness notes (`[Agent Harness…` dropped; leading `[You …]`/`[The user is …]` blocks removed).
- **Memory card** injected into a new session: per kind (in enum order) items sorted by (uses, updated) desc, lines `- [kind] text`, total ≤1200 bytes; wrapped `[What you remember about the user, … ]`.

### 4.2 `memory-vectors.json` + embeddings (MemoryIndex.swift)

`{"model": "<embedding model>", "vectors": {"<sha256(text)[:12 bytes] hex>": [floats]}}` — keys are hashes of the *prefixed* document text. Changing model resets vectors.
- **Windows port (since 0.5.0):** stored as `memory-vectors.bin` (b"DMV1", uint32 header length, JSON header `{model, dims, keys}`, then unit-length float32 vectors), written from a snapshot on a worker thread; query vectors are never saved (in-memory LRU of 64); vectors are dropped as soon as their notes/turns are. The old `memory-vectors.json` is migrated once. Details: `src/dictator/memory/index.py` docstring.
- Embedder = OpenAI-compatible `POST <llmBaseURL>/embeddings {model, input[]}`, timeout 15 s, provider headers. Default model by provider: openrouter `nvidia/nemotron-3.5-embed-8b:free`, openai `text-embedding-3-small`, ollama `nomic-embed-text`; config `embeddingModel` `""`=default, `"off"`=disabled.
- Prefixes: qwen3-embedding → query `Instruct: Given a question about the user, retrieve notes and past conversations that answer it\nQuery: `; nomic → `search_query: ` / `search_document: `; nemotron/e5 → `query: ` / `passage: `.
- `batchSize 32`, `maxPerSearch 128` new embeddings per search, warm-up up to 2000 in background, failure cooldown 60 s (falls back to keywords), prune vectors not in current items+turns at startup, save debounce 2 s.

### 4.3 Recall algorithm (constants)

`rank(query, texts, dates)`:
1. keywords = normalised tokens >2 chars minus stopwords (and language function words); per text score += 3 (word >5 chars) or 2 for each query word that equals a token or is a prefix of one (word >3).
2. semantic = cosine(query vec, doc vecs) if index enabled.
3. hit if keyword>0 or (sim ≥ `semanticFloor 0.12` and sim ≥ best − `semanticMargin 0.1`).
4. sort by `sim + 0.05·keyword`, tie → newer date.
- `recall` tool: items ranked (empty query → most recent), increments `uses`; conversations = top 3 turns (text `User: …600\nAssistant: …600`).
- **Automatic per-turn context** (`context(for:chat:…)`), only for messages ≥12 chars not starting `/` or `[Agent Harness`:
  - query = `recallQuery(text)`: text outside `[...]`; if <30 chars append ≤150 chars of quoted context; cap 240 chars (head 120 … tail 120 on word boundaries).
  - local lines: with embeddings, items with sim ≥ `contextFloor 0.35` top 5 (`- #id text`) + other-chat turns ≥0.35 top 2 (`- YYYY-MM-DD, another chat: the user said “…300”; you replied “…300”`), waiting `contextTimeout 3 s` (quick mode 0.25 s then keyword fallback); without embeddings keyword lines with score ≥4 top 3.
  - deep lines (parallel) from Hindsight within `DeepMemory.contextWait` (1.5 s, or 0 if the median of last 5 recalls was slower); late answers kept per chat 10 min and offered on the next message if it shares keywords (5-char prefixes) or is shorter than 60 chars.
  - select ≤3 lines, ≤1200 bytes, skipping lines already shown in this chat session (per-chat set, 100 sessions remembered); output `[Possibly related, from the memory on the user's Mac; ignore what doesn't fit:\n…\n]`.
- **Daily review**: health tick every 15 s; every 40 ticks (10 min) if `dueForReflection` run a detached agent turn `memory-review-<ts>` (timeout 600, no memory) with `reflectionPrompt` (≤30 000 chars of turns since last review, current items, optional Telegram usage digest) asking for a JSON array of `{"op":"add|update|remove",...}`; `applyReflection` applies ≤60 ops.

### 4.4 Deep Memory (Hindsight) — DeepMemory.swift

- Install = add-on `memory` (§1.3). Models served by the host: `MemoryModelStore` downloads to host and the guest copies from `/harness/models/files/<path>` after polling `/harness/models/status` (`waiting|downloading b t|ready|failed …`) every 2 s for ≤1 h, verifying sha256:
  - `multilingual-e5-small/model_qint8_avx512_vnni.onnx` (118 346 824 B), tokenizer.json, sentencepiece.bpe.model, tokenizer_config.json, special_tokens_map.json, config.json — from `huggingface.co/intfloat/multilingual-e5-small` pinned rev.
  - `ms-marco-MultiBERT-L-12/ms-marco-MultiBERT-L-12.zip` (103 473 926 B, flashrank reranker) unzipped into `/var/lib/harness-hindsight/flashrank`.
  - Download: resume on stall (30 s request timeout, 4 attempts with progress), checksum verify, can adopt files already downloaded by the Telegram app (shared container).
- Env (`/etc/harness-hindsight/env`): API 127.0.0.1:8888, 1 worker, LLM provider openai at `http://127.0.0.1:8080/llm/v1` key `harness` model `harness-fast`, LLM concurrency 2, retain concurrency 1 (12 000 completion tokens), recall concurrency 4, embeddings onnx e5-small int8, reranker flashrank (max candidates 100, low 20), DB pool 1..10, batch sizes 8/16, `OMP_NUM_THREADS=2`, `MALLOC_ARENA_MAX=2`, offline HF flags, MCP disabled.
- Host talks to it over vsock port 8888; bank path `/v1/default/banks/telegram-user`.
  - Bank create `PUT {name:"Telegram user", mission, retain_mission, enable_observations:true}` (mission: learn about the user; assistant messages are context; never keep secrets). 404 on stats → bank rebuilt from host memory.
  - Recall `POST …/memories/recall {query≤1200, budget low|mid, max_tokens, types:[observation,world,experience], query_timestamp}`; per-turn context uses budget low, 600 tokens, timeout 8 s, results with score ≥0.15, ≤6 lines `- (YYYY-MM-DD) fact`.
  - Reflect `POST …/reflect {query, budget low, max_tokens 1500}` timeout 90 s.
  - Learned list `GET …/memories/list?type=observation&limit=100`; stats `GET …/stats`; ops `GET …/operations?status=pending|failed`; retry `POST …/operations/<id>/retry` (crashed retains with "recovery attempts", checked ≤ every 30 min).
- **Sync rules** (`scheduleSync`, serial queue, triggered after each turn, each memory change and every 5 min):
  - Turns after `turnsThrough` from non-eval, non-`memory-review*` chats; send when ≥`batchTurns 4` pending, or oldest pending ≥`flushAfter 10 min`, or forced. Grouped per chat per day as documents `chat-<chat>-<yyyy-MM-dd>[-n]`, `update_mode: append`, tags `conversation`, ≤12 000 chars per item (user ≤3000, assistant ≤1500 per turn, after `redact`), ≤10 items per request, `async:true`.
  - Facts: each memory item changed since last sync → document `fact-<id>` (`replace`, tags fact+kind, content `About the user (<kind>): <text>`); deleted items → `DELETE …/documents/fact-<id>`.
  - Usage digests (optional Telegram app usage log) per day → `usage-<day>`.
  - State file `deep-memory.json` `{turnsThrough, facts{id: updatedEpoch}, usageThrough, retried[≤200], bankReady, lastSync, lastError, paused, recalls[≤5 durations]}`.
- **Recall health**: `slowRecallsBeforePause 3` failures → stop asking for 10 min (background probes continue); recall tool timeout 15 s; `pendingOperations` reported when slow.

### 4.5 GuestMemory.swift — only the zram swap boot snippet (not user memory).

### 4.6 Porting notes for memory
- Keep the three layers separate: (a) `memory.json` facts + turns on the host (authoritative, user-editable), (b) optional host-side vector cache over the provider's embeddings endpoint, (c) optional Hindsight in the guest that is *derived* from (a) and can be rebuilt any time (bank 404 → full resync).
- Provenance: `remember` stores `source` from the InjectionGuard `_source` parameter (e.g. which chat/agent/automation), shown in the UI; tool callers never set it.
- Deep memory is only "active" when the add-on is installed and not paused (`setPaused`, UI toggle); `status()` exposes running/facts/observations/documents/pending/failed ops/pending turns/last sync/last error.
- Eval chats (`-77777…`) and `memory-review*` sessions are never retained.
- `/memory clear confirm` wipes items and turns; deep memory `clear()` deletes the bank and sets `turnsThrough = now` so old turns aren't re-sent.

---

## 5. Automations, timers, loops, goals, tasks, agents, missions, hooks, integrations

All stores: JSON in `paths.root`, ISO-8601 dates, atomic writes; ids via `IdCounter(beside: url)` (counter file next to the store) or `nextId`. Results that equal `NOTHING` (automations) or `NO_REPLY` (`SilentReplyFilter.token`) are not posted.

### 5.1 Automations — `automations.json` (`[Automation]`)
`Automation{id, kind: watch|schedule, title≤80, chat?, instructions, reportTo (chat key), everyMinutes, nextRun, paused, lastSeen (msg id), lastRun, lastResult, runs, created, agent?}`. Max 30; tick 15 s.
- watch: chat required; every 1..1440 min (default 5); default instructions "Tell me about anything important or addressed to me."; each tick reads new messages since `lastSeen` (first run only sets the baseline), runs session `automation-<id>` with `watchPrompt` (≤3-sentence notification or exactly `NOTHING`; read-only; nonce-fenced third-party text).
- schedule: title+prompt; `at` | `in_minutes` (≤366 d) | `every_minutes` (≤31 d); session `automation-<id>-<run>` with `schedulePrompt` (user not watching, no questions, short answer). With `agent` the session becomes `<agent.sessionKey>-automation-…` and the prompt is wrapped by the agent persona. Outbox retries delivery.

### 5.2 Timers — `timers.json`
`ChatTimer{id, chat, message, due, created}`; ≤86 400 s, ≤50 pending; due counted from `TurnClock` start of the user's message if the call happens within 30 s of it; nothing runs at ring time, the bot posts the message exactly; delivery retry every 5 s up to 10 min.

### 5.3 Loops (`/loop`) — `loops.json`
`ChatLoop{id, chat, agent?, session, prompt, pace: fixed|self_paced, interval?, scheduled, nextRun, runs, quiet, failures, lastRun, lastReply, reason, fallback, created, expires}`. Parse `/loop [5m|every 2 hours] prompt`, interval 60 s..7 d; commands list/stop/stop all (also HTTP `GET/POST` loop endpoints for the app). Limits: 10 per chat, 50 total, lifetime 7 d, self-paced fallback 20 min, `loop_next` delay 60..3600, jitter ≤120 s, 3 failures stop, retry 2 min after restart / 30 min after usage limit, tick 5 s (idle 60 s). Each run is a turn in the chat with a header note; reply `NO_REPLY` when nothing new; last run notes the 7-day end.

### 5.4 Goals (`/goal`) — `goals.json`
`/goal <condition> [turns=N] [time=90m]` (default 25 turns / 3 h, max 100 / 24 h, min 60 s, condition ≤4000), `/goal`/`status`, `clear|stop|off|reset|cancel|none`, `resume`. `ChatGoal{id, chat, key, agent?, condition, maxTurns, maxSeconds, startedAt, status: active|paused|achieved|impossible|exhausted|stopped|failed, turns, quietTurns, lastReason, pausedReason, finishedAt, retries, checkIns, waitingSince, log[≤24 {role,text≤3000,tools≤30}], resumedPast}`.
Loop: after each agent turn an **evaluator** (separate LLM call, `evaluatorSystem`, transcript ≤16 000 chars) returns `{"verdict":"met|not_met|impossible","reason"}` (synonyms accepted); not_met → next turn with the reason; quiet (no tools) ≤3 turns; retries 3 with delays 10/30/90 s; error replies (key rejected, out of credits, rate limit, usage limit) pause; waiting on background work → check-ins at 30 min doubling up to 2 h, ≤3; lockdown pauses; progress event `goal_progress`.

### 5.5 Plan mode (`/plan <task>`)
Prepends instructions: read-only steps only (Telegram refuses changing actions this turn), answer with ```` ```plan ```` block `Title:` + ≤12 numbered steps; user approves with "Run Plan".

### 5.6 Background tasks — `tasks.json` (BackgroundTasks.swift)
`BackgroundTask{id, title≤80, prompt, chat, startedAt, status: running|finished|failed|stopped, finishedAt, result, attempts, transcript[≤400 Entry{kind text|tool|status, text≤6000, tool, call, emoji, started, ended, output≤800}], session, agent?, agentName, agentSession}`. Max 3 running, timeout 3600 s, 3 attempts, 50 kept, delegations ≤5 concurrent, depth ≤4; resumes interrupted tasks on start; events `assistant_message`, `task_progress`; caller resolution via `AgentLink.activeChat` (ambiguous caller → refuse). Also tracks external runs (bot mentions). Delivery to Telegram with ≤12 attempts; `sendFile` ≤40 MB.

### 5.7 Custom agents — `agents.json`
`CustomAgent{id, name, instructions≤8000, created, speed: fast|deep|auto, conversation?, scratch?, avatar?{emoji, palette 0..11, shape 0..5}}`; max 30 (+10 scratch agents for evals/temporary). Keys: `sessionKey = custom-agent-<id>-<createdEpoch>`, `chatKey = agent-<id>-<createdEpoch>`, member key `<chatKey>-in-<chat>`, side session `<chatKey>-side` (used when its chat is busy; a note about the side exchange is added to its chat). Work folder `~/work/agents/<slug>`. Persona prompt: "You are "<name>", a custom agent … Stay in this role …" + teammates line (≤12) + "<caller> asks you:". Default avatars: animal emoji `(id*7) % n`, palette `id % 12`, shape `(id/3) % 6`.
- `ask_agent`: synchronous turn on the agent's session via `AgentLink.message(remember:false, lane)`, `askTimeout 300 s` (then cancel), stopped asks remembered 60 s, exchanges announced to the UI (`AgentExchange` asked/answered/failed).
- `delegate_to_agent`: a BackgroundTask with `Delegation{agent, caller, wake, relay}`; result posted back and, with `wake`, the caller gets a turn (`wakeTimeout 900`). An agent can't delegate to itself.

### 5.8 Groups — `groups.json`
`AgentGroup{id, name, members[ids, first = lead], created, discuss?, summary?, avatar?}`; max 20, ≤8 members. All members answer the user's message in parallel (`groupPrompt`: everyone line vs. "named" line when addressed by name); optional discussion round and lead summary (ClientServer+GroupTurn).

### 5.9 Chat ties (ChatAgentTies.swift)
`add_agent_to_chat` = an AppHook `mention_received` titled "Mentions and replies to you" with `chats:[numeric chat id]` and the agent; shared hook per agent/report chat; `/kick <name>` removes.

### 5.10 App hooks — `hooks.json` + `hook-inbox.json`
`AppHook{id, event, title, instructions, agent?, chats?[ids], paused, runs, lastRun, created, reportTo, lastDelivered, lastError}`; events: transforms `before_send, before_edit, before_caption, before_story_post, before_poll_send` (rewrite text synchronously, timeout 8 s, on-device 3 s, keep `<fN>` formatting tags, poll JSON rule) and reactions `message_received, mention_received, message_sent, chat_opened, link_opened, call_ended, voice_received, gift_received, member_joined, download_finished, reaction_received, story_posted`. Without chats, message/voice hooks apply only to private chats. Max 20 hooks; batches coalesce 12 s, ≤20 messages, ≤5 attempts, dedupe ids 7 d / 5000; text ≤4000; screening step (fast model, `RUN` or skip, 12 s, 160 tokens) for message/mention/sent/link/reaction/member events before waking the agent. Events originate in the Telegram app (another study).

### 5.11 Missions — `missions.json`
`Mission{id, title, goal, kind: outreach|booking|staff|purchase|other, status: active|waiting|needs_user|done|cancelled, autonomy: draft|send, rules, budget, deadline, chat, agent?, contacts[], events[≤200 {at,text}], created, updated, deadlineNoted, deadlineRetryAt, failedWakes}`; `Contact{id, name, channel, address, status, note, offer, lastContact, followUpAt, followUp, followUps}`; contact statuses `new contacted replied offer negotiating accepted declined booked assigned acknowledged in_progress reported done overdue no_answer` (closed: declined booked done accepted no_answer). Limits 20 open, 40 contacts, show 30 events, 3 follow-ups per contact (then mark no_answer), tick 30 s; due follow-ups/deadline → wake turn on `mission-<id>-<epoch>` with `wakePrompt` (call `mission_get` first, act, update contacts, log; reply ≤2 lines or `NO_REPLY`); posted as `🎯 **title**`; 3 failed wakes pause (retry 30 min). `json.safety` carries autonomy-specific safety rules.

### 5.12 Claude Code (ClaudeCode.swift, `claude-code.json`)
Settings `{enabled true, askEachTask true, allowShell true, model "", folders[]}`. Runs host `claude -p <task> --output-format stream-json --verbose --permission-mode acceptEdits (--allowedTools Bash | --disallowedTools Bash) [--model] [--resume <uuid>] --append-system-prompt "...Stay inside <folder>... end with summary"` in the folder (default: project open in Xcode); env strips `ANTHROPIC_API_KEY/AUTH_TOKEN/BASE_URL, CLAUDECODE, CLAUDE_CODE_ENTRYPOINT, CLAUDE_CODE_SSE_PORT` so the user's subscription is used; one job per folder; confirm on Mac when `askEachTask` or folder unknown ("Always allow" turns `askEachTask` off); waits 270 s, ≤40 steps kept; status via `claude --version`, `claude auth status --json`.

### 5.13 Gmail / Google (Google/*.swift)
OAuth client from env `AGENT_HARNESS_GOOGLE_CLIENT_ID/_SECRET` or `<root>/google-oauth.json` (`installed.client_id`). Loopback sign-in (`accounts.google.com/o/oauth2/v2/auth`, PKCE S256 with 48-byte verifier, random state, scopes `openid email` + Gmail scopes, `access_type=offline`, `prompt=consent`, `include_granted_scopes=true`, `login_hint` when known), token `oauth2.googleapis.com/token`, revoke on sign-out, credentials `{email, refreshToken, accessToken, expiresAt, scopes}` in the Keychain; missing granted scopes → failure. Sign-in timeout 300 s. `GmailConnector{isConfigured, isSignedIn, signIn}` used by `connect`.

### 5.14 Phone calls (Phone/*.swift)
Provider Bland AI (`https://api.bland.ai/v1`, `authorization: <key>` header): body `{phone_number, task, first_sentence, max_duration, wait_for_greeting:true, record:false, language?, voice?, from?}`. Settings `{from, dailyLimit (default 10, ≤100), concurrentLimit (default 2, ≤5), askFirst (default true), calls[≤200 {id, provider, to, goal, started, ended, status, minutes, price}]}`; minutes default 5 max 30; goal ≤4000; final statuses `completed failed busy no-answer canceled cancelled ended error`; numbers must be international E.164, 8..15 digits, emergency/service/premium prefixes refused, numbers masked in logs; confirm per call unless disabled; wait polls every 5 s.

### 5.15 Widgets (WidgetLibrary.swift, GuestWidgets.swift)
Saved widget bundles `<root>/widgets/<name>.tar.gz` (gzip magic, ≤4 MB). Guest `harness_widgets.py` long-polls `/harness/widgets/next?wait=25` and runs `~/widgets/<name>/handler <data≤64 B>` (30 s, answer ≤1024 B) for interactive widget buttons; also executes `vm_stats`, `vm_exec` (bash -lc, ≤600 s, cwd ~/work, output tail 32 000), `vm_kill`, `secrets`, `plugin_setup`.

### 5.16 Evals (skim)
`Evals.swift`: suites `default quick team work cases tools tools-again injection`; eval chats prefixed `-77777` can't send/start tasks; checks contains/avoids/tool-used; results `evals.jsonl`; excluded from deep memory.

### 5.17 Slash commands (Commands/*.swift)
`/status /model /models /limit /log /vm /restart /login /logout /harness|/commands /tools /tool`, `/tasks /stop <id> /automations /pause|/resume|/cancel <id> /agents [remove X] /ask <agent> <msg> /hooks`, `/loop`, `/goal`, `/plan`, `/memory [review|clear confirm] /recall q /remember text /forget <id>`, `/plugins /plugin <markdown> /install /uninstall /mcp [add id [name cmd]|remove|on|off|tools|rule <srv> <tool> allow|confirm|deny]`, `/permissions [full on|off|<action> rule] /block /unblock /scripts /secrets [add NAME reason|remove NAME] /approvals`. Most call the same tool handlers (`toolReply(service, tool, args)`).

### 5.18 Guest → host HTTP surface used by these features (ProxyServer, guest `http://127.0.0.1:8080`)

| route | used by | purpose |
|---|---|---|
| `GET /harness/tools/<service>` | harness_mcp.py | tool list + instructions |
| `POST /harness/<service>/<tool>` | harness_mcp.py | tool call → `{ok, result|error, fence?}` |
| `GET /harness/widgets/next?wait=25`, `POST /harness/widgets/result` | harness_widgets.py | host→guest job queue (plugin_setup, vm_exec, vm_stats, vm_kill, secrets, widget handlers) |
| `GET /harness/widgets/names` | guest | saved widget names |
| `GET /harness/secrets.env` | bootstrap | secrets as `export` lines |
| `GET /harness/models/status`, `GET /harness/models/files/<model>/<file>` | memory add-on | search model hand-off |
| `GET /harness/bootstrap.sh`, `GET /harness/maintenance.sh` | VM boot | scripts |
| `POST /harness/log` | `/usr/local/bin/harness-log` | journal lines incl. `plugin <id>: …` progress |
| `POST /harness/builtin` | harness-guard hook | approve Hermes built-in tools |
| `GET /harness/guardian/next`, `POST /harness/guardian/result` | guest guardian | integrity checks |
| `POST /harness/web/<action>` | harness-web provider | search/fetch |
| `GET /harness/uploads/<up_id>` | open_attachment | user attachments |
| `POST /harness/tgcloud` | tgapp | Serverless deploy proxy |
| `/llm/v1/*` | Hermes, Hindsight | OpenAI-compatible LLM proxy (`harness-fast`, `harness-deep`) |

### 5.19 End-to-end flows worth reproducing

1. **"Connect my Notion"**: agent → `plugins.connect("my notion")` → resolver → `notion` is in `RemoteMCPApp.catalog` → `MacMCPServers.connectInBackground` saves server + starts `connect` → `MCPHTTPClient.start` gets 401 → `MCPSignInNeeded` → `signIn` (discovery, DCR, PKCE, browser) → tokens in Keychain → `tools/list` cached → agent calls `macmcp.list_mac_tools` then `call_mac_tool(server:"notion", …)`; every tool `confirm` until the user picks "Always allow".
2. **"Connect GitHub"** (vm plugin): `connect` → plugin json + opens `github.com/settings/tokens` + `secrets.request(GITHUB_TOKEN)` → bridge runs setup in guest → `plugin_installed` → agent calls `request_secret` which blocks until the user stores the key → `secrets.env` refreshed → agent follows `GUIDE.md`.
3. **User turn with memory**: host receives text → `memory.context` (local + deep, ≤3 lines) appended as a bracket note → new session also gets the memory card + installed plugin card → Hermes answers → `onTurn` records the turn, schedules deep sync → every 10 min the reflection check may run the daily review.
4. **Delegation**: chat A → `delegate_to_agent(Researcher, task, wake:true)` → BackgroundTask on `custom-agent-…` session with persona prompt → result posted to chat A as the agent (avatar, name) → if `wake`, chat A gets a turn to use the result → reply to user.
5. **Mission follow-up**: `mission_contact(..., contacted:true, follow_up_minutes:120)` → tick finds `followUpAt` due → wake turn on `mission-<id>-<epoch>` → agent reads replies, updates contact/offer, logs → `🎯 title` update or `NO_REPLY`.

---

## 6. Windows mapping

### 6.1 Ports as-is (pure logic or guest-side)
- `.md` plugin parser/serialiser, Integrations store, connect resolver, command expansion; all bundled vm plugins (they run in the Linux guest — WSL2/Docker/Hyper-V keep bash, apt, `~/.local/bin`).
- Add-on install scripts (bash/systemd) if the guest stays a systemd Debian (WSL2 with systemd or a Hyper-V VM). In Docker (see `study/hermes-docker`) replace systemd units with supervisord/s6 and drop the kernel/GRUB/zram/desktop bits.
- Guest assets verbatim: `harness_mcp.py`, `harness_widgets.py`, Whisper server, `docsearch`, `speak`, `webpage`, hermes plugins (`harness-guard`, `harness-web`, `harness-context`).
- Tool catalog schemas/descriptions, ToolRouter, ToolSchemas relaxation, InjectionGuard logic.
- UserMemory, MemoryIndex (embeddings over HTTP), recall/context algorithm, daily review; DeepMemory HTTP client and sync; MemoryModelStore (download+sha256).
- Automations, timers, loops, goals (+evaluator), plan mode, background tasks, custom agents, groups, ties, hooks store/batching, missions; all JSON state.
- MCP stdio and Streamable-HTTP clients, OAuth (PKCE + DCR + loopback), RemoteMCPApp catalog, paste import parser.
- Gmail OAuth + REST, Bland phone calls, phone-number validation, web search/fetch (DuckDuckGo/Bing scrape), image generation.

### 6.2 Needs Windows equivalents
| Mac piece | Windows replacement |
|---|---|
| vsock (`socat VSOCK-LISTEN`, ports 8642/8643/8644/8888, proxy 8080) | WSL2: localhost forwarding / `wsl --exec` + TCP; Hyper-V VM: AF_HYPERV (hvsocket) or host-only TCP; Docker: published ports bound to 127.0.0.1 |
| Keychain (`SecretStore`, MCP tokens, Google creds) | Windows Credential Manager via `keyring` (WinVault) or DPAPI-encrypted files (`win32crypt.CryptProtectData`) |
| `MacConfirmation` modal approvals | Toast with buttons (`windows-toasts`/`win11toast`) or app dialog (Qt/WinUI); keep script ids `mcp:<srv>.<tool>`, `gmail-send`, `phone-call`, `claude-code`, `macfile` |
| `mac-apps` (agent-desktop, Accessibility) | Windows UI Automation MCP: `pywinauto`/`uiautomation` (UIA tree snapshot/find/click/type/set-value/toggle/scroll), or reuse an existing Windows-MCP server; keep tool names `get_mac_guide→get_desktop_guide`, `inspect_*`, `operate_*`; no permission prompt needed, but gate by rules |
| Agent cursor overlay (CursorAgents) | Layered transparent topmost window (Qt/tk `WS_EX_LAYERED|WS_EX_TRANSPARENT`) per agent id, same colour logic |
| Xcode plugin + XcodeAutopilot + Apple profile | Drop. Optional: VS Code/Visual Studio MCP presets; `claude_code` default folder = active VS Code workspace (`code --status` or recent workspaces) |
| `render_on_mac` (Blender Metal) | Same flow with Blender CLI on Windows (`blender.exe -b -E CYCLES -- --cycles-device OPTIX|CUDA|HIP`) |
| `media` service (Vision, AVFoundation, Speech, NaturalLanguage, Translation, Apple Intelligence) | OCR: `Windows.Media.Ocr` via `winrt`/`winsdk` or Tesseract; video: ffmpeg/ffprobe + frame OCR; speech: faster-whisper on host (or reuse guest Whisper); text: `lingua`/`langdetect` + spaCy NER + VADER; translate: Argos Translate offline; `ask_on_device`: Phi-Silica (Copilot+ PCs, Windows AI APIs) or a local ONNX/ollama model, else hide |
| `mac` scripts (AppleScript: notes, reminders, calendar, notification, volume, open link) | `os.startfile`/`webbrowser`, toast notifications, `pycaw` volume, Outlook COM (`win32com`) or Microsoft Graph for calendar/To Do, OneNote/Sticky Notes or a Markdown notes folder |
| MCP launch PATH (`/opt/homebrew/bin`…, `/usr/bin/env`) | Resolve via `shutil.which` with PATHEXT (`npx.cmd`, `uvx.exe`), add `%APPDATA%\npm`, `%USERPROFILE%\.local\bin`, `%USERPROFILE%\.cargo\bin`, winget paths; spawn with `CREATE_NO_WINDOW`; Job Objects to kill trees on shutdown; install hints: `winget install OpenJS.NodeJS.LTS` / `astral-sh.uv` |
| `AddonProfiles.detected` (/Applications) | Registry `HKLM/HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall` DisplayName + Start Menu .lnk scan |
| Claude Code runner | Works on Windows (`claude.exe`/npm shim); Bash tool requires Git Bash; strip same env vars |
| Telegram for macOS app hooks/ActionBroker | depends on the Windows Telegram client strategy (other study); hooks store/batching ports, event sources don't |
| Paths `~/Library/Application Support/AgentHarness` | `%APPDATA%\Dictator` (state), `%LOCALAPPDATA%\Dictator` (VM, models, cache) |
| `MemoryModelStore` adopting Telegram's shared container | drop (download only) |
| Desktop add-on (XFCE, GRUB kernel switch) | drop for WSL2/Docker; WSLg or noVNC if a guest desktop is wanted |

### 6.3 Suggested Python package layout

```
dictator/
  paths.py                    # %APPDATA%/%LOCALAPPDATA% roots, state file names (memory.json, mcp.json, ...)
  statefile.py                # atomic JSON load/save, ISO dates, IdCounter, debounced saver
  secrets/vault.py            # keyring/DPAPI; secrets.env rendering; mac_only set
  plugins/
    manifest.py               # PluginManifest parse/markdown/expand (§1.1)
    library.py                # built-in + user .md dirs, stamp cache
    integrations.py           # integrations.json, defaults/declined, markInstalled race guard
    connect.py                # resolver + aliases + stop-words
    addons/                   # HarnessPlugin defs; scripts kept as .sh/.py resources
      registry.py, scripts/{toolbox,memory,whisper,speech,office,devkit,browser,search,tinyasr}.sh
      install.py              # maintenance/background runners, progress parser, failures/backoff
    profiles.py
  mcp/
    stdio_client.py, http_client.py, oauth.py, token_store.py
    servers.py                # HostMCPServers: rules, approvals, backoff, catalog, call
    import_parse.py, remote_catalog.py
    builtin/desktop_uia.py    # Windows UI Automation MCP server (replaces mac-apps)
  tools/
    kit.py                    # ToolService, ToolReply, ToolArguments, ToolRouter, schema relax
    catalog/{gmail,harness,media,memory,miniapp,phone,plugins,widgets,macmcp,secrets,tasks,telegram,web}.py
  memory/user_memory.py, index.py, embedder.py, models_store.py, deep.py, review.py
  automation/automations.py, timers.py, loops.py, goals.py, plan_mode.py, missions.py, hooks.py
  agents/custom.py, groups.py, ties.py, avatar.py, background_tasks.py, link.py (Hermes API/SSE client)
  integrations/google/{oauth.py,gmail.py}, phone/{bland.py,calls.py,numbers.py}, claude_code.py, blender_render.py
  windows/{confirm.py, toast.py, scripts.py, media.py, overlay.py, apps_detect.py, procs.py}
  guest/assets/               # harness_mcp.py, harness_widgets.py, hermes plugins, PLUGINS.md (copied into guest)
  proxy/server.py             # /harness/* routes, /llm/v1, tools/<svc>, <svc>/<tool>, widgets/next|result, secrets.env, models/*
  commands/*.py               # slash commands mapping to tool calls
plugins/*.md                  # copied verbatim; mark xcode/mac-apps Mac-only (replace mac-apps with windows-apps.md)
```
