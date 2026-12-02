# 01 — Dictator VM / guest side (for the Windows + Docker port)

Source: `D:\Dev\harness\upstream-dictator\Sources\HarnessCore` (Swift). All constants below are quoted from code;
file names are given as `File.swift:symbol`. "Guest" = the Debian VM; "host" = the macOS app (`Harness`).

---

## 0. One-paragraph model

The host owns everything sensitive (model keys, policies, Telegram, Mac). The guest is a disposable Debian 13 VM
running **Hermes Agent** (NousResearch/hermes-agent) as user `hermes`, exposing Hermes' OpenAI-style API server on
`127.0.0.1:8642`. The only host<->guest channels are **vsock**: the guest reaches a host HTTP proxy at vsock CID 2
port **8080** (bridged to guest `127.0.0.1:8080` by socat), and the host opens vsock **8642** (Hermes API, bearer key
random per boot), plus optional plugin ports **8643** (Whisper), **8644** (TinyASR), **8888** (Hindsight deep memory).
Every model call goes guest -> `http://127.0.0.1:8080/llm/v1/...` -> host proxy, which swaps the placeholder key
`vm-placeholder` for the real key. Every Dictator tool is an MCP stdio server (`harness_mcp.py`) that POSTs to
`http://127.0.0.1:8080/harness/<service>/<action>`. All guest config is (re)applied **on every boot** by
`/harness/bootstrap.sh` served by the proxy, so config changes never need a new image. Internet is a NIC that is
present or absent; when present, user `hermes`' traffic is transparently redirected through an egress relay that asks
the host per connection.

---

## 1. Provisioning

### 1.1 Base image and disk (`ImageStore.swift`)
- Image: `https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-arm64.tar.xz`, verified against
  `.../SHA512SUMS` (SHA-512; cached copy of SHA512SUMS used if offline and the archive is cached). Download: 4 attempts,
  resume data, delays `[3, 10, 30]` s; HTTP 4xx = permanent.
- Cached as `cache/debian-genericcloud-arm64.tar.xz`; `tar -xJf` -> `disk.raw` -> moved to `vm/disk.raw`, then
  **sparse-truncated** to `diskGB` (default 16 GB). Previous provisioned disk kept as `disk-before-reset.raw`.
- Seed: cloud-init NoCloud ISO `vm/seed.iso` via `hdiutil makehybrid -iso -joliet -default-volume-name cidata`
  containing `user-data` (= `GuestScripts.userData`) and `meta-data`:
  ```
  instance-id: hermes-<uuid-lowercase>
  local-hostname: hermes-vm
  ```
- Provision VM: EFI boot (`efi-variables`, `machine-identifier` deleted first so they are regenerated), virtio-blk
  disk (cached, full sync) + read-only seed, NAT NIC, virtio console -> `vm/console.log` (previous kept as
  `console.previous.log`), entropy, traditional balloon, one vsock device. Resources = `HarnessResources.setup`:
  `cpus = max(config.cpus, min(hostCPUs-1, 6))`, `memoryMB = max(config.memoryMB, plugins' minimumMemoryMB,
  min(limitMB, 6144))` where `limitMB = phys > 8192 ? min(phys-4096, phys*3/4) : 2048`.
- Free space check before setup: `setupRoomBytes = 8 GiB`.

### 1.2 cloud-init user-data (verbatim structure, `GuestScripts.userData`)
```yaml
#cloud-config
hostname: hermes-vm
output:
  all: "| tee -a /var/log/cloud-init-output.log /dev/hvc0"
users:
  - default
  - name: hermes
    gecos: Hermes Agent
    shell: /bin/bash
    lock_passwd: true          # NOTE: no sudo rule anywhere in the repo
bootcmd:
  - systemctl mask --now apt-daily.timer apt-daily-upgrade.timer unattended-upgrades.service
  - mkdir -p /etc/dpkg/dpkg.cfg.d; echo force-unsafe-io > /etc/dpkg/dpkg.cfg.d/harness-setup; rm -f /var/lib/man-db/auto-update
  - sed -i -E 's/^Types: deb deb-src$/Types: deb/' /etc/apt/sources.list.d/*.sources; sed -i -E '/^deb-src /d' /etc/apt/sources.list
  - printf 'Acquire::ForceIPv4 "true";\nAcquire::Retries "5";\nAcquire::Languages "none";\nDPkg::Lock::Timeout "900";\nAcquire::http::Timeout "30";\nAcquire::https::Timeout "30";\n' > /etc/apt/apt.conf.d/99harness
  - <network check: writes /run/harness-netcheck.py and runs it with nohup>
write_files: (see 1.3)
runcmd:
  - [bash, /usr/local/bin/harness-provision]
```
Network check (`SetupNetwork.networkCheckScript`): Python threads probe `deb.debian.org:80` (plain TCP) and
`raw.githubusercontent.com, github.com, opencode.ai, pypi.org` on 443 (TLS handshake), 3 tries, 5 s apart; each
writes `HARNESS_NET ok <host>` or `HARNESS_NET fail <host> <dns|connect|timeout|tls>` to `/dev/hvc0` and
`/var/log/harness-net.log`. The host scans the console tail for these (and apt error strings) to diagnose blocked
networks. Hosts the host itself probes: cloud.debian.org, deb.debian.org, raw.githubusercontent.com, github.com,
objects.githubusercontent.com, opencode.ai, pypi.org, files.pythonhosted.org.

### 1.3 Files written by cloud-init
| Path | Content |
|---|---|
| `/etc/modules-load.d/harness-vsock.conf` | `vmw_vsock_virtio_transport` |
| `/etc/default/grub.d/99-harness.cfg` | `GRUB_TIMEOUT=0`, append `console=hvc0` |
| `/etc/systemd/system/harness-bridge.service` | `ExecStartPre=-/sbin/modprobe vmw_vsock_virtio_transport`; `ExecStart=/usr/bin/socat TCP-LISTEN:8080,bind=127.0.0.1,reuseaddr,fork VSOCK-CONNECT:2:8080`; `Restart=always RestartSec=1`; WantedBy multi-user |
| `/etc/systemd/system/harness-agent-listener.service` | `ExecStart=/usr/bin/socat VSOCK-LISTEN:8642,reuseaddr,fork TCP:127.0.0.1:8642`; Restart=always 1s |
| `/etc/systemd/system/hermes-gateway.service` | see below |
| `/etc/systemd/system/harness-maintenance.service` | `Type=oneshot`, `After/Requires=harness-bridge`, `Before=hermes-gateway`, `ExecStart=/usr/local/bin/harness-maintenance`, `TimeoutStartSec=3600` |
| `/usr/local/bin/harness-maintenance` | wait up to 30 s for `GET /harness/ping`; `curl -fsS --max-time 10 http://127.0.0.1:8080/harness/maintenance.sh -o /run/harness-maintenance.sh && bash /run/harness-maintenance.sh`; `exit 0` |
| `/etc/systemd/system/harness-journal.service` + `/usr/local/bin/harness-journal` | `journalctl -f -n 0 -o cat -u hermes-gateway.service \| while read line; do printf 'hermes: %s\n' "$line" \| harness-log; done` (Restart=always 2s) |
| `/usr/local/bin/harness-log` | `curl -fsS --max-time 5 --data-binary @- http://127.0.0.1:8080/harness/log >/dev/null 2>&1 \|\| true` |
| `/usr/local/bin/harness-bootstrap` | `set -euo pipefail`; wait up to 60 s for `/harness/ping`; `curl -fsS .../harness/bootstrap.sh -o /tmp/harness-bootstrap.sh; bash /tmp/harness-bootstrap.sh` |
| `/usr/local/bin/harness-provision` | the provisioning script (1.4) |

`hermes-gateway.service` (verbatim):
```ini
[Unit]
Description=Hermes Agent gateway (API server for the Telegram client)
After=harness-bridge.service
Requires=harness-bridge.service
[Service]
User=hermes
WorkingDirectory=/home/hermes
Environment=HOME=/home/hermes
Environment=PATH=/home/hermes/.local/bin:/home/hermes/.opencode/bin:/usr/local/bin:/usr/bin:/bin
Environment=OPENCODE_DISABLE_AUTOUPDATE=1
Environment=OPENCODE_DISABLE_MODELS_FETCH=1
ExecStartPre=/usr/local/bin/harness-bootstrap      # runs as hermes (User= applies)
TimeoutStartSec=300
ExecStart=/home/hermes/.local/bin/hermes gateway run --replace
Restart=always
RestartSec=5
RestartPreventExitStatus=78
[Install]
WantedBy=multi-user.target
```
Drop-ins added later at boot: `timeout.conf` (`TimeoutStartSec=300`), `90-harness-memory.conf`
(`OOMPolicy=continue OOMScoreAdjust=-800 MemoryHigh=85% MemoryMax=92%`), `harness-guardian.conf`
(`ExecStartPre=+/bin/sh -c 'test ! -e /var/lib/harness-guardian/gateway-blocked'`), desktop plugin
`50-harness-desktop.conf` (`DISPLAY=:0`, `XAUTHORITY=/home/hermes/.Xauthority`).

### 1.4 `/usr/local/bin/harness-provision` (reconstructed faithfully, `set -uo pipefail`)
Helpers: `report() { echo "$*"; echo "$*" | harness-log; }`; `fail <log> <msg>` = tail 40 lines of log to host,
`report "PROVISION_FAILED <msg>"`, `sync; poweroff`; `netfail` maps curl exit codes (5,6 dns; 7 connect; 28 timeout;
35,51,53,54,58,59,60,77,80,83,90,91 tls; 22 http) and reports `provision: network <host> <kind>`;
`reach <host>` = `curl -fsS --connect-timeout 10 --max-time 20 https://<host>/` then netfail.
`aptget() { apt-get -o Dpkg::Options::=--force-confold "$@" 2>&1 | tee -a /var/log/harness-apt.log; }`,
`DEBIAN_FRONTEND=noninteractive`.

1. Up to 3 tries (sleep 5,10): `aptget update && aptget install -y socat curl git ca-certificates libatomic1 nftables
   xz-utils unzip` (`firstPackages`). Fail hard if socat/curl/git missing.
2. Background job: `aptget install -y build-essential` (`laterPackages`), 3 tries.
3. `modprobe vmw_vsock_virtio_transport; systemctl daemon-reload; systemctl start harness-bridge.service`; wait for
   `/harness/ping` (20 x 0.5 s). `report "provision: packages ready, kernel $(uname -r)"`.
4. If `GET /harness/maintenance.sh` exists (only when internet is OFF and default plugins install during setup):
   run it in background -> `/var/log/harness-defaults.log`.
5. Background "tools" job: opencode
   ```bash
   su - hermes -c 'curl -fsSL https://opencode.ai/install | bash -s -- --no-modify-path'   # 3 tries, sleep 10,20
   test -x /home/hermes/.opencode/bin/opencode; ln -sf /home/hermes/.opencode/bin/opencode /usr/local/bin/opencode
   su - hermes -c 'mkdir -p ~/.config/opencode ~/work && curl -fsS http://127.0.0.1:8080/harness/files/opencode.json -o ~/.config/opencode/opencode.json'
   su - hermes -c 'cd ~/work && OPENCODE_DISABLE_AUTOUPDATE=1 timeout 180 /home/hermes/.opencode/bin/opencode run "reply with ok"'
   # success == log contains "no model key in this mode|harness_policy" (the provision proxy has no key -> 403)
   ```
   opencode version is **not pinned** (whatever opencode.ai/install serves).
6. `update-grub`; `systemctl mask systemd-networkd-wait-online.service`.
7. Hermes: `curl -fsSL --connect-timeout 20 --max-time 180 --retry 3 --retry-delay 5 <installerURL> -o /tmp/hermes-install.sh`
   then up to 3 tries (sleep 15,30, waits for build-essential first on retry):
   `su - hermes -c 'bash /tmp/hermes-install.sh <installArgs>' >>/var/log/hermes-install.log`. A watcher forwards
   installer lines starting with `→ ` or `✓ ` as `provision: agent: ...` (progress milestones: "uv ready",
   "prerequisites ok", "Hermes Agent cloned", "bootstrap Python ready", "Installing dependencies", "dependencies
   installed", "config prepared", "Building the hermes command", "app products and hermes command ready").
   - `installerURL` = `https://raw.githubusercontent.com/NousResearch/hermes-agent/<tag>/scripts/install.sh` if a
     release tag is known, else `.../main/scripts/install.sh`.
   - `installArgs` = `--non-interactive --skip-browser --skip-computer-use --channel <stable|main>` plus
     `--commit <40-hex sha>` when channel is stable and the release's `target_commitish` is a full SHA.
     `hermesChannel` other than `"main"` is coerced to `"stable"`.
   - Release = GitHub API `repos/NousResearch/hermes-agent/releases/latest` (non-draft, non-prerelease; ETag; cached
     24 h in `hermes-release.json`; fallback HEAD `.../releases/latest` redirect). Tested ceiling:
     `HermesCompatibility.tested = 0.22.7`.
   - If `~/.local/bin/hermes` is missing, symlink the first `~/.hermes/**/.hermes/bin/hermes` found (maxdepth 5).
   - Hermes layout: checkout `~/.hermes/hermes-agent` (git), config `~/.hermes/config.yaml`, logs `~/.hermes/logs`,
     skills `~/.hermes/skills`, plugins `~/.hermes/plugins`, SQLite DBs `~/.hermes/*.db`, uv `~/.hermes/tools/uv-*/uv`.
8. **uv**: `uv=$(ls -1 /home/hermes/.hermes/tools/uv-*/uv | sort -V | tail -n1)`; if it runs,
   `install -m 0755 -o root -g root "$uv" /usr/local/bin/uv` (so root plugin installs reuse it).
9. Wait for tools job and build-essential (fail if build-essential failed).
10. Warm-up (caches Python deps while network is up):
    `su - hermes -c 'hermes config set API_SERVER_KEY provision-warmup-0123456789 && timeout 90 hermes gateway run'`;
    poll `http://127.0.0.1:8642/health` (160 x 0.5 s); `pkill -INT -u hermes -f "gateway run"`; fail if not ready or log
    has "requirements not met|Installing Python dependencies failed"; `hermes config unset API_SERVER_KEY`.
11. "Prepare": `su - hermes -c 'curl .../harness/bootstrap.sh -o /tmp/harness-prepare.sh && timeout 300 bash ...'`
    (best effort; pre-applies settings so first boot only re-runs changed lines), then
    `pkill -u hermes -f harness_widgets.py`, unset API_SERVER_KEY, `rm -f ~/.harness/secrets.env`.
12. Wait up to 1200 s for the defaults job (step 4); on timeout kill it, `pkill apt-get/dpkg`, `dpkg --configure -a`.
13. `systemctl enable harness-bridge harness-agent-listener harness-journal harness-maintenance hermes-gateway`;
    restore dpkg fsync / man-db; `touch /etc/cloud/cloud-init.disabled`; `apt-get clean`;
    `report PROVISION_OK`; `sync; poweroff`.

Host side (`Harness+Lifecycle.swift:bootProvisioning`): proxy with `llmKey: nil`; overall timeout 3600 s; watchdog
every 30 s: no guest event for `provisionStallTimeout = 600` s -> stop; no event for `provisionNetworkGrace = 180` s
and console shows package hosts blocked -> stop. Retry: stalled w/o outcome -> up to `provisionAttempts = 3`;
`PROVISION_FAILED` -> retried once; network-blocked -> no retry. On `PROVISION_OK`: `rename(disk.raw -> base.raw)`,
reset `plugins.json` (record defaults that reported `plugin <id>: installed`), write `vm/image.json`
`{"version": 2}` (`GuestScripts.imageVersion = 2`; plugins require >= 2).

### 1.5 Per-boot `/harness/bootstrap.sh` (runs as `hermes` in `ExecStartPre`; `GuestScripts.bootstrap`)
Idempotence trick: `applied=$HOME/.harness/configured`; `confighash` = sha256 of `~/.hermes/config.yaml`. A shell
function `hermes()` records each `printf '%q '` command line into `configured.next`; if the stamp's first line equals
the current config hash and the exact line was applied before, it is skipped. At the end the stamp is rewritten
`{ confighash; cat configured.next; } > configured`. (`API_SERVER_KEY` is always set via the real binary.)

`hermes config set` keys, in order (`P` = `http://127.0.0.1:8080/llm/v1`, `K` = `vm-placeholder`, `M` = config.model,
`C` = context 200000, or 272000 when provider == chatgpt):
```
model.provider custom | model.base_url P | model.api_key K | model.default M
auxiliary.vision.{provider custom, base_url P, api_key K, model M}
auxiliary.compression.{provider custom, base_url P, api_key K, model M}
model.context_length C | auxiliary.compression.context_length C
compression.enabled true | compression.threshold 0.25
tools.tool_search.listing_max_tokens 12000
tools.tool_search.defer [vision_analyze, image_generate, text_to_speech, web_extract, execute_code, delegate_task,
  patch, skill_manage, session_search, todo_list, process_manage, cronjob_manage, manage_connections, computer_use,
  browser_exec, browser_cdp, browser_dialog, browser_vault, drive_preview, gui_tour, desktop_preview,
  annotate_preview, manage_catalog, show_tip, desktop_project, close_terminal, set_theme, read_terminal,
  read_window_below, focus_pane]
tools.tool_search.threshold_pct 10
platform_toolsets.api_server "[<toolsets>[, computer_use][, browser]]"   # extras if /var/lib/harness/computer-use or /var/lib/harness/browser-tool exist
delegation.max_concurrent_children 3
for route in harness-fast harness-deep:
  platforms.api_server.extra.model_routes.<route>.model <route>
  platforms.api_server.extra.model_routes.<route>.provider custom
  platforms.api_server.extra.model_routes.<route>.base_url P
  (unset) platforms.api_server.extra.model_routes.<route>.api_key
  model_overrides.custom.<route>.context_window C
skills.creation_nudge_interval 40
agent.api_max_retries 3 (1 for chatgpt) | agent.auto_recovery_cycles 5 (0 for chatgpt)
API_SERVER_KEY <per-boot random 48-hex> | API_SERVER_HOST 127.0.0.1 | API_SERVER_PORT 8642
approvals.mode off (autoApprove) | manual
memory.memory_enabled false | memory.user_profile_enabled false ; `hermes tools disable memory`
plugins.hook_callback_timeout 210
plugins.enabled [harness-web, harness-guard, harness-context]   (internet off: [harness-guard, harness-context], rm harness-web, unset web.backend)
web.backend harness                                             (internet on only)
mcp_servers.<id>.command /usr/bin/python3
mcp_servers.<id>.args ["/home/hermes/.harness/harness_mcp.py", "<id>", <serverArguments>...]
mcp_servers.<id>.timeout <t> | mcp_servers.<id>.supports_parallel_tool_calls <bool>
user VM MCP servers (config.vmServers): mcp_servers.<id>.command /bin/bash,
  args ["-c", <launcher>, "mcp-<id>", <command>, <args>...], timeout 120; retiredVMServers -> config unset
```
Toolsets (`GuestScripts.toolsets`): `config.toolsets` minus `memory`, minus `web` when offline, plus required
`vision, delegation, code_execution`, plus `web` if internet. Default ->
`terminal, file, skills, todo, cronjob, vision, delegation, code_execution, web`.
VM-server launcher: sources `~/.harness/secrets.env` (or, if `secrets` names are listed, only
`export NAME=` lines for those names via grep+eval), then `exec "$@"`.

Files fetched by bootstrap (`fetch name dest` = `curl -fsS --max-time 10 .../harness/files/<name> -o dest.tmp && mv`):
`repair_db.py` (run: SQLite `PRAGMA quick_check` on `~/.hermes/*.db`, `.recover`/iterdump into fresh DB, keeps
`.malformed-<ts>`), `repair_skills.py` (adds missing YAML front matter to `SKILL.md`), `harness_mcp.py`, 8 skills
-> `~/.hermes/skills/harness/<name>/SKILL.md` (proactive-jobs, follow-ups, daily-brief, inbox-audit, sender-triage,
missions, telegram-screen, telegram-themes; only installed if absent or matching a retired hash), `SOUL.md` ->
`~/.hermes/SOUL.md` (system persona; mentions internet/approval mode), `ASSISTANT.md`, `DESKTOP.md` (if desktop
marker), `addon-<id>.md` per `/var/lib/harness/addons/*` marker (appended pointer lines to SOUL.md), `WIDGETS.md`,
`MINIAPPS.md`, `ADDONS.md`, `harness_widgets.py` (restarted with `setsid python3` if changed or not running; log
`~/.harness/widgets.log`), widget bundles (`GET /harness/widgets/names`, then `GET /harness/widgets/bundle/<name>`
tar.gz into `~/widgets`), symlink `~/.local/bin/python -> python3`, `opencode.json`, `PLUGINS.md`, Hermes plugins
`harness-context/{plugin.yaml,__init__.py}` (= `Resources/request_context.py`), `harness-guard/{plugin.yaml,__init__.py}`
(checked with sha256 against host digest), `harness-web/*` (internet only). Finally
`(umask 077; curl .../harness/secrets.env -o ~/.harness/secrets.env)` and logs `bootstrap: hermes configured for <model> via the host proxy`.

opencode config (`GuestFiles.openCodeConfig`):
```json
{"$schema":"https://opencode.ai/config.json","autoupdate":false,"share":"disabled","model":"harness/<model>",
 "provider":{"harness":{"npm":"@ai-sdk/openai-compatible","name":"Dictator proxy",
   "options":{"baseURL":"http://127.0.0.1:8080/llm/v1","apiKey":"vm-placeholder","headers":{"X-Harness-Client":"opencode"}},
   "models":{"<model>":{"name":"<model>"}}}}}
```

### 1.6 MCP servers registered (all via `harness_mcp.py`; `ToolCatalog.services`)
NOTE: docs/usage.md says "two MCP servers (telegram and mac)" — the code registers **13**:

| id | timeout s | server args |
|---|---|---|
| telegram | 240 | `parallel=read_messages,get_messages,message_context,search_messages,list_chats,search_chats,unread_count,unread_chats,chat_info,chat_members,read_comments,list_folders,list_topics,list_contacts` `wait=50` |
| mac | 240 | — |
| secrets | 240 | — |
| tasks | 330 | — |
| widgets | 60 | — |
| plugins | 700 | — |
| macmcp | 330 | — |
| harness | 330 | — |
| memory | 220 | — |
| web | 200 | `parallel` |
| media | 300 | `parallel` |
| gmail | 400 | `parallel=search,read` `wait=210` |
| phone | 1980 (`(30+3)*60`) | — |
(`wait` = `max(10, timeout - 190)`; `supports_parallel_tool_calls` true when parallel or parallelTools.)

`harness_mcp.py` (source embedded in `GuestFiles.harnessMCP`, served at `/harness/files/harness_mcp.py`, saved to
`~/.harness/harness_mcp.py`): MCP over stdio JSON-RPC (protocol default `2024-11-05`, serverInfo `{name: <service>,
version: 1.1.0}`). `BASE = $HARNESS_URL or http://127.0.0.1:8080/harness/`. `tools/list` = `GET BASE+tools/<service>`
(5 tries) -> `{tools, instructions}`. `tools/call` = `POST BASE+<service>/<action>` JSON body, timeout 320 s, reply
`{ok, result|error, fence?, env?}`; if `env` present it rewrites `~/.harness/secrets.env` (0600); `fence` wraps result
in `<data_<fence>>...</data_<fence>>` (prompt-injection fencing). Client-side helpers: attach files as base64
(`send_file`, `set_photo`, ...; 40 MB cap, voice waveform via ffmpeg), chunked upload `video_chunk` (16 MB chunks,
200 MB cap) for `media/analyze_video|transcribe_audio`, images (`<=4`, 20 MB), widget source + tar.gz bundle from
`~/widgets/<name>/widget.loom` (O_NOFOLLOW), saves downloads to `~/downloads`, `~/previews`, `~/mac-files`,
`~/images`, attachments `GET BASE+uploads/up_<id>` -> `~/uploads`; `plugins/install_plugin|connect` writes
`~/.harness/plugins/<id>/{GUIDE.md,setup.sh}`, runs setup (600 s), posts `plugin_installed`. Serial calls that waited
> `wait` s are refused ("Not run: it waited too long ...").

### 1.7 Plugins (`Plugins.swift`, `PluginAddons.swift`, `DeepMemory.swift`)
Defaults: `toolbox`, `memory`. Others: whisper, speech, office, devkit, browser, search, desktop, tinyasr. Signature =
first 8 bytes hex of SHA-256(version + installScript); `plugins.json` stores `{version, installedAt, signature, diskOnly}`.
- **toolbox** apt: python-is-python3 python3-pip python3-venv python3-requests python3-bs4 python3-lxml
  python3-html5lib python3-pil python3-numpy python3-pandas python3-matplotlib python3-yaml python3-openpyxl
  python3-docx python3-pypdf python3-dateutil python3-tz python3-markdown jq ripgrep fd-find sqlite3 ffmpeg
  imagemagick poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus zip p7zip-full file bc less tree rsync
  fonts-dejavu-core (+ `toolbox.json` extras); writes `/etc/pip.conf` `break-system-packages = true`;
  pip: `yt-dlp markdownify` (+extras); symlinks python, fd.
- **memory (Deep Memory / Hindsight)** v4, min 4096 MB: apt `postgresql postgresql-contrib python3-venv socat openssl
  curl postgresql-<ver>-pgvector`; system user `hindsight`; DB `hindsight` with `vector` ext, password in
  `/etc/harness-hindsight/db-password`; venv `/opt/harness-hindsight` with `uv pip install
  'hindsight-api-slim[local-onnx]==1.1.0' flashrank 'openai<3'` (3 tries, stall 90 s); models copied from host via
  `GET /harness/models/status` (poll until `ready|failed <reason>`) and `GET /harness/models/files/<path>` with sha256
  check into `/var/lib/harness-hindsight/models` (+ flashrank zip); env file `/etc/harness-hindsight/env`
  (`HINDSIGHT_API_HOST=127.0.0.1`, `PORT=8888`, `LLM_BASE_URL=http://127.0.0.1:8080/llm/v1`, `LLM_API_KEY=harness`,
  `LLM_MODEL=harness-fast`, ONNX `intfloat/multilingual-e5-small`, reranker `ms-marco-MultiBERT-L-12`, offline
  `HF_HUB_OFFLINE=1`, footprint tuning `DB_POOL 1..10, OMP_NUM_THREADS=2, MALLOC_ARENA_MAX=2`, ...); units
  `harness-hindsight.service` (User=hindsight, `MemoryMax=3G`, Nice=5) and `harness-hindsight-listener.service`
  (`socat VSOCK-LISTEN:8888,reuseaddr,fork TCP:127.0.0.1:8888`); self-test via `/health/ready` and a bank
  PUT/recall/DELETE.
- **whisper** v3 (min 4096 MB): venv `/opt/harness-whisper`, `pip install faster-whisper`, model `base` int8 CPU
  pre-downloaded; HTTP server `127.0.0.1:8643` (`GET /health`, `POST /transcribe?languages=a,b`, 25 MB cap) as
  `User=nobody MemoryMax=1200M`; listener `socat VSOCK-LISTEN:8643,...`. Host calls it with raw HTTP over vsock.
- **tinyasr**: port 8644 (`socat -t 30 VSOCK-LISTEN:$PORT,...`).
- **desktop** (min 4096 MB): XFCE + lightdm autologin hermes + chromium + xdotool..., switches to the non-cloud arm64
  kernel via GRUB, `hermes computer-use install`; host shows it through a VZ virtio-gpu 1440x900 scanout (no VNC).
  Markers `/var/lib/harness/desktop`, `/var/lib/harness/computer-use`. **No Docker equivalent without X/VNC work.**
- Markers: `/var/lib/harness/addons/<id>` (installed), `/var/lib/harness/defaults/<id>` (= signature, background
  installs), `/var/lib/harness/browser-tool`.

Install paths:
1. **During provisioning** (internet OFF only): `/harness/maintenance.sh` = `HarnessPlugins.setupScript(together:)`
   (parallel subshell jobs, apt serialized with `flock /run/harness-apt.lock`, `aptFirst` snippets first, each job
   reports `plugin <id>: installed`).
2. **Before boot via a maintenance VM** (`Harness.maintain`): copy target disk -> `vm/maintenance.raw`, boot in
   `.maintenance` mode (NAT NIC always), `harness-maintenance.service` fetches `maintenanceScript(for:)` /
   `(together:)`: wait for DNS of deb.debian.org (enables DHCP via `/etc/systemd/network/99-harness-maintenance.network`
   if needed), `apt-get update`, install, touch marker, `report "PROVISION_OK <ids>"`, poweroff. On success
   `rename(maintenance.raw -> target)`. Targets: `base.raw` then `disk.raw` if it exists. Timeout
   `maintenanceTimeout = 2400` s x plugin count. Plugins can only be installed when the VM is stopped.
3. **Background on the running disk** (internet ON, defaults only; `installsDefaultsInBackground = config.internet`):
   appended to the boot script as `HarnessPlugins.backgroundLauncher` -> writes `/run/harness-background.sh`,
   `systemd-run --unit=harness-background --collect -p Nice=10 -p RuntimeMaxSec=3600`; waits up to 300 s for
   `:8642/health`, up to 120 s for DNS, installs what lacks a matching `/var/lib/harness/defaults/<id>`, reports
   `plugin <id>: installed|present|failed: ...`. Host records them `diskOnly: true` (lost on reset -> reinstalled).

### 1.8 Per-boot maintenance script (run mode; `HarnessPlugins.bootScript`), executed as root before the gateway
Concatenation of:
- `internetScript` (internet only): write `/etc/systemd/network/99-harness-internet.network`
  (`[Match] Name=en*` / `[Network] DHCP=yes`), restart networkd. Then **`EgressGuest.bootScript`** (1.9).
- **`GuestGuardian.bootScript`**: installs `/opt/harness-guardian/{guardian.py,integrity.py}` (0600, dir 0700),
  `harness-guardian.service` (`python3 -I -S /opt/harness-guardian/guardian.py`, Restart=always 2s,
  Before=hermes-gateway), the gateway-blocked drop-in, `kernel.yama.ptrace_scope=1`, masks `systemd-resolved` and
  writes a plain `/etc/resolv.conf` with the upstream nameserver; waits <= 10 s for `/run/harness-guardian.ready`.
  The guardian long-polls `GET /harness/guardian/next?wait=25` and posts `/harness/guardian/result` over a
  **privileged** vsock connection; jobs: `snapshot restore window clean live sweep thaw kill block_gateway
  unblock_gateway` — integrity snapshots of the agent's startup files and **cgroup v2 taint windows** under
  `/sys/fs/cgroup/harness-taint/w<id>` (moves hermes processes, `cgroup.freeze`, `cgroup.kill`).
- `diskScript`: GRUB `fsck.repair=yes`; forwards dmesg EXT4/I-O/OOM lines (`disk: ...`) via a `systemd-run` unit.
- `GuestMemory.zramScript`: zram0 = MemTotal/2, zstd (fallback lz4), `swapon -p 100`, `vm.swappiness=100`,
  `vm.page-cluster=0`.
- `GuestHealth.bootScript`: `/usr/local/bin/harness-disk-guard` + timer (OnBootSec=2min, every 10min): if `/` >= 85%
  used: `apt-get clean`, `journalctl --vacuum-size=64M`, clear `~/.cache` (except huggingface, whisper),
  `~/.npm/_cacache`, files >7 days in `~/downloads ~/uploads`, >2 days in `/tmp /var/tmp`; reports
  `diskguard: before=X after=Y freed_mb=Z`. Gateway memory drop-in (above). `harness-oom-adjust` loop sets
  `oom_score_adj=500` on gateway children except `harness_mcp.py`/`harness_widgets.py`.
- `gatewayTimeoutScript`, `memoryTuningScript` (Hindsight env tweaks), desktop check, whisper server refresh.
- `backgroundLauncher(missing defaults)` (1.7.3).

### 1.9 Egress guard (internet ON only; `EgressGuest.swift`)
nftables table `inet harness_egress`:
```
chain redirect_out { type nat hook output priority -100; policy accept;
  meta skuid "hermes" ip daddr != 127.0.0.0/8 meta l4proto tcp redirect to :3129
  meta skuid "hermes" udp dport 53 redirect to :5353 }
chain filter_out { type filter hook output priority 0; policy accept;
  meta skuid "hermes" meta nfproto ipv6 ip6 daddr != ::1 reject
  meta skuid "hermes" ip daddr != 127.0.0.0/8 meta l4proto udp udp dport != 53 reject
  meta skuid "hermes" tcp dport 53 reject
  meta skuid "hermes" ip daddr != 127.0.0.0/8 meta l4proto icmp reject }
```
`/opt/harness-egress/egress.py` (root, `harness-egress.service`): TCP relay on `127.0.0.1:3129` uses
`SO_ORIGINAL_DST`, peeks the first bytes to get TLS SNI or HTTP Host (must match the dialed IP when it is a literal),
resolves owning pid via `/proc/net/tcp` + `/proc/*/fd` (taint window, label, git-fetch-only), then
`POST /harness/egress {"host","port","dns","process"}` over privileged vsock -> `{"allow": bool}` (timeout 200 s,
3 s for DNS). DNS proxy on `127.0.0.1:5353` (A queries only; refused if denied; forwards to upstream resolver).
Fallback if nft fails: `iptables -I OUTPUT -m owner --uid-owner hermes ! -d 127.0.0.0/8 -j REJECT` or stop the gateway.
Root (apt, plugin installs) is not redirected. Hermes built-in tool calls are also gated by the `harness-guard`
Hermes plugin (`pre_tool_call` hook -> `POST /harness/builtin`, blocks on refusal; read-only tools allowed if host
unreachable).

---

## 2. Host <-> guest channels

### 2.1 Ports
| Port | Direction | Guest side | What flows |
|---|---|---|---|
| vsock 8080 (CID 2) | guest -> host | `harness-bridge`: `socat TCP-LISTEN:8080,bind=127.0.0.1 ... VSOCK-CONNECT:2:8080` | HTTP/1.1 to host `ProxyServer`: `/llm/v1/*`, `/harness/*` |
| vsock 8642 | host -> guest | `harness-agent-listener`: `socat VSOCK-LISTEN:8642 ... TCP:127.0.0.1:8642` | Hermes API server; host `AgentLink` sends `Authorization: Bearer <agentAPIKey>` |
| vsock 8643 | host -> guest | whisper listener | `POST /transcribe` |
| vsock 8644 | host -> guest | tinyasr listener | dictation ASR |
| vsock 8888 | host -> guest | hindsight listener | deep memory REST (`/v1/default/banks/...`) |
| guest-local 3129 / 5353 | in guest | egress relay / DNS | redirected hermes traffic |

Host accepts vsock 8080 connections in `HarnessVirtualMachine.listener(_:shouldAcceptNewConnection:)`; a connection is
**privileged** iff its vsock **source port <= 1023** (`GuestGuardian.reservedPortLimit`), i.e. bound by root. Root
services bind a free port in 1023..512 (`GuestGuardian.transport` `Privileged` HTTPConnection, `AF_VSOCK`).
Root-only routes: `/harness/egress`, `/harness/guardian/next`, `/harness/guardian/result`, `/harness/guardian/claim`.
`connectToGuest(port:)` = vsock connect with 10 s timeout, returns a dup'd fd.

### 2.2 Keys
- `agentAPIKey` = `Harness.randomKey()` = 24 random bytes hex (48 chars), new **every boot**, written into Hermes as
  `API_SERVER_KEY` by bootstrap.sh (which is generated per proxy instance, so the script itself carries the key —
  it is served to any guest process that can reach 8080).
- Placeholder model key in the guest: `vm-placeholder` (Hindsight uses `harness`). Real key added by the proxy
  (`config.llmProvider.headers(key:)` or `Authorization: Bearer <key>`). Provision/maintenance proxies have
  `llmKey: nil` -> `/llm/*` answers 403 `{"error":{"message":"the harness has no model key in this mode","type":"harness_policy"}}`.

### 2.3 Proxy routes used by the guest (`ProxyServer.swift`)
| Route | Purpose |
|---|---|
| `GET /harness/ping` | `pong` |
| `GET /harness/bootstrap.sh` | per-boot config script (1.5) |
| `GET /harness/maintenance.sh` | boot/maintenance/setup root script, 404 if none |
| `POST /harness/log` | guest log lines (each line -> `onGuestEvent` + journal) — the provisioning/progress protocol |
| `GET /harness/files/<name>` | guest files (`GuestFiles.file(named:)`, skills/*, plugin files) |
| `GET /harness/tools/<service>` | MCP tool list + instructions |
| `POST /harness/<service>/<action>` | tool call (max 32 concurrent heavy calls, else 503) |
| `GET /harness/uploads/<id>` | user attachments |
| `GET /harness/secrets.env` | `export NAME=value` lines (empty in lockdown) |
| `GET /harness/widgets/next?wait=25`, `POST /harness/widgets/result` | long-poll job queue for `harness_widgets.py` (actions `plugin_setup`, `vm_stats`, `vm_exec`, `vm_kill`, `secrets`, widget handlers) — this is how the host **runs commands in the guest** (`Harness.vmRun`) |
| `GET /harness/widgets/names`, `/harness/widgets/bundle/<n>` | widget sources |
| `GET /harness/models/status`, `/harness/models/files/<p>` | deep-memory model files |
| `POST /harness/builtin` | harness-guard hook decision |
| `POST /harness/egress` (root) | egress allow/deny |
| `GET /harness/guardian/next`, `POST .../result` (root) | guardian job queue (`runIntegrity`) |
| `<ServerlessDeployProxy.routePrefix>/...` | Telegram serverless deploys |
| `/llm/v1/{chat/completions, embeddings, models, generation, key}` | model proxy (`LLMPolicy.allowedPaths`; chatgpt only chat/completions, models; only `POST chat/completions` is a completion). Rewrites model, caps tokens, daily limit, deep-memory hourly budget; header `X-Harness-Client` labels caller |

### 2.4 Internet on/off
- `run` mode: NIC (VZ NAT) attached **only if `config.internet`**; otherwise **no network device at all**, vsock only.
  Maintenance and provision modes always have NAT. Changing `internet` restarts the VM.
- Internet on -> DHCP enabled at boot + egress guard + `harness-web` plugin (`web.backend harness`, web search via
  host `web/web_search`, `web/web_fetch`) + toolset `web`; defaults install in background.
- Internet off -> SOUL says "The VM has no internet"; defaults install in setup/maintenance VMs before first start.
- Lockdown (`applyLockdown`) forces `internet=false, autoApprove=false` and remembers old values.
- Agent updates (`AgentUpdater`) run inside the running VM and need github/pypi; the egress guard allows
  `AgentUpdater.hosts` (github.com, api.github.com, codeload.github.com, objects.githubusercontent.com,
  release-assets.githubusercontent.com, pypi.org, files.pythonhosted.org) while `updateRunning`. With internet off
  there is no NIC, so an update would fail (not handled specially — could not find code that adds a NIC for updates).

---

## 3. Lifecycle

### 3.1 Boot (`Harness.run` -> `boot`)
1. Refuse if storage is moving or the external drive is missing. `recoverInterruptedUpdate()` (if
   `vm/agent-update-in-progress` exists and not updating: rename `disk-before-update.raw` back), settle restore point
   and old reset copies.
2. Pending default plugins (not current by signature) when internet is off -> install via maintenance VMs first
   (batch, then one-by-one on failure). `disk-plugins-pending.json` -> add plugins to current `disk.raw` before boot.
3. `config.memoryMB = max(config.memoryMB, installed plugins' minimumMemoryMB)`; `growDisk(diskGB)` (truncate up only).
4. Model key: local/custom-without-key -> `LLMProvider.localKey`; ChatGPT sign-in -> `"chatgpt"`; else Keychain key or
   fail `missingSecret(.llm)`.
5. Crash recovery from `vm/running` marker (below). Reset disk = delete `disk.raw`, `sessions.json`, `running`, then
   `copyItem(base.raw -> disk.raw)` (APFS clone).
6. If background defaults missing -> boot with setup-sized CPUs/RAM.
7. New `ProxyServer` (per boot: new agentAPIKey, bootstrap, boot maintenance script + background launcher), new
   `HarnessVirtualMachine(.run)`, `AgentLink` (connect = vsock 8642). Write marker `booting <n> kept|clean`.
8. `link.waitUntilReady(timeout: 180)` (polls `GET /health`). Ready -> marker `ready`, phase `.ready`, resume tasks,
   replay pending requests, `checkAgentAfterBoot` (probe version via `vm_exec`; if older than `config.agentVersion`
   -> re-run the update), start idle memory reclaim and the health watch. Not ready: if `gatewayBlocked` -> marker
   `gateway-blocked`, phase failed, VM keeps running; else `bootTimedOut`: restart VM up to
   `bootTimeoutRestarts = 3`, then stop with failure.
9. On stop: clean stop (no error, not forced) deletes the marker. `neverStarted` restores the previous marker.

### 3.2 Crash recovery (`Harness.recovery(marker:)`, `bootAttempts = 2`)
| marker content | meaning next start |
|---|---|
| (missing) | `.none` (clean previous stop) |
| `ready` / `gateway-blocked` / anything not `booting` | `.keepDisk` (ran but didn't stop cleanly; keep disk) |
| `booting N ...`, N < 2 | `.keepDisk`, failedBoots = N |
| `booting N ...`, N >= 2 | `.cleanSnapshot`; if it was `kept`, current disk -> `disk-before-reset.raw` (kept 7 days) |
(docs/architecture.md says an unclean stop always restarts from the clean snapshot — the code only does so after 2
consecutive boots that never got ready.)

### 3.3 Health watch (`watch`/`watchTick`)
- `healthInterval = 15` s; when the link is quiet for `quietAfter = 600` s and nothing is pending, probe only every
  `quietHealthInterval = 60` s.
- Every tick: if `console.log` grew and its last 64 KB contain "Remounting filesystem read-only" / "Aborting journal
  on device" -> restart VM (or stop if host free < 1 GiB). On probe failure: kernel panic text ("Kernel panic - not
  syncing") -> restart. `unhealthyAfter = 3` failures -> phase `.starting` ("not responding"); `restartAfter = 8`
  failures (120 s) -> incident + `onUnresponsive` (app does stop + start).
- Every 20 ticks: deep-memory sync, restore-point / disk-copy settling, model sign-in renewal; every 40: memory review.
- App-level retry (`BootRetry`): failed start retried after `[10, 30, 90]` s (last repeats), not while
  provisioning/installing a plugin or quitting.
- Guest disk full: `diskguard` after >= `warnPercent = 90` -> incident + `autoGrowDisk`: `diskGB += 8` (max 128 GB,
  needs host free >= 8*3+20 = 44 GB), applied on next restart. OOM kill lines -> incident.
- Stop: `requestStop()` (ACPI), force stop after 20 s; Ctrl-C/SIGTERM handlers stop gracefully.

### 3.4 Disks, snapshots, reset (`vm/` dir; `Harness+DiskCopies.swift`)
- `base.raw` = clean snapshot (post-provision + plugins installed via maintenance). `disk.raw` = live disk
  (APFS clone of base). `reset()` deletes `disk.raw`, `sessions.json`, `running` -> next run clones base.
- `disk-before-reset.raw`: kept on clean-snapshot recovery or reprovision; removed after `resetCopyLifetime = 7 days`;
  can be "put back" (`renamex_np RENAME_SWAP` with disk.raw).
- `disk-before-update.raw`: restore point (sparse clone) before an agent update; removed after
  `restorePointLifetime = 24 h` or the first real turn after the update.
- `maintenance.raw`: temp copy during plugin install.
- `removeVM()` deletes `vm/` and `cache/` (+ `sessions.json`), keeps settings/keys/memory.

### 3.5 Memory reclaim (`VMMemoryReclaim.swift`)
Balloon-based: thread ticks every 60 s; when the agent is idle >= 600 s, at most every 1800 s: read guest
`MemAvailable` (via `vm_stats`), `target = max(floor, configured - min(available-512, configured))` with
`floor = max(1024, configured/4)`; needs gain >= 256 MB; set balloon target, hold 20 s (or until busy), then return
full memory. (Purpose: make the guest drop caches so macOS gets pages back.)

### 3.6 Storage move (`Harness+Storage.swift`, `VMStorage.swift`)
Moves `vm/` and `cache/` (only) to `<picked>/Dictator VM` (`config.vmLocation`); refuses while running/updating, inside
the default root, nested, read-only, or without `needed + 1 GiB`; warns on sparse-less FS (exfat, msdos, fat, ntfs,
smbfs, ...). Copies with `COPYFILE_CLONE|DATA_SPARSE`, verifies sizes, then switches and deletes the source.
Missing volume -> phase failed, never re-provisions in its place.

### 3.7 Agent updates (`AgentUpdates.swift`, `Harness+AgentUpdate.swift`)
Target = latest GitHub release (checked every 24 h). Auto-update (`autoUpdateAgent`) only 02:00–06:00, idle, phase
ready, not the `agentFailedVersion`; after a failure pause 12 h. Steps: wait idle (<= 30 min) -> `probeCommand`
(tag via `git describe --exact-match` in `~/.hermes/hermes-agent`, `rev-parse HEAD`, `hermes --version`, list of
`mcp_servers:` keys in config.yaml) -> need 2 GiB free -> stop VM -> restore point (`disk-before-update.raw` +
`agent-update-in-progress`) -> start -> wait for `getent hosts github.com` (90 s) -> run in background via `vm_exec`:
```bash
set -o pipefail
git -C "$HOME/.hermes/hermes-agent" fetch --force --tags origin main || exit 10
curl -fsSL --connect-timeout 20 --max-time 180 --retry 3 --retry-delay 5 "<installer URL for tag>" -o /tmp/hermes-update.sh || exit 11
bash /tmp/hermes-update.sh --non-interactive --skip-browser --skip-computer-use --channel <ch> [--commit <sha>] </dev/null
# (no commit known: "$HOME/.local/bin/hermes" update)
```
output `~/.harness/agent-update.log`, exit code `~/.harness/agent-update.code`, polled every 5 s, timeout 20 min ->
restart VM -> checks: version == target (4 probes, 15 s apart), no MCP server lost, no new errors in
`~/.hermes/logs/*.log` since the mark, smoke turn ("Reply with the single word ok") -> success records
`config.agentVersion/agentCommit`, clears gateway block. Any failure -> stop, rename restore point back, start, smoke.
`hermesChannel` is used only for the installer `--channel` (provision + update) and diagnostics.

### 3.8 Instance lock (`InstanceLock.swift`)
`<root>/harness.lock`, `open(O_CREAT|O_RDWR|O_CLOEXEC, 0600)` + `flock(LOCK_EX|LOCK_NB)` polled every 0.25 s
(app waits 8 s, CLI `run` waits 5 s), writes the owner pid; `owner` read back for the "already running (pid N)"
message. `ChildProcesses.finish`: terminate, wait `grace`, then SIGKILL.

---

## 4. Configuration and files

### 4.1 `config.json` (`HarnessConfig`; pretty, sorted keys; unknown/missing keys -> defaults)
| Field | Default | Notes |
|---|---|---|
| model | `anthropic/claude-sonnet-5.5` | `hermes model.default` |
| allowedModels | `[]` | proxy rewrites others to `model` |
| llmBaseURL | `https://openrouter.ai/api/v1` | upstream (host side only) |
| dailyRequestLimit | `UsageCounter.unlimited` (0) | |
| maxTokens | 16384 | proxy cap |
| toolsets | `terminal, file, skills, todo, cronjob` | see 1.5 |
| cpus | 2 | VM vCPUs |
| memoryMB | 4096 | raised to plugin minimums |
| diskGB | 16 | sparse; auto-grow +8 up to 128 |
| hermesChannel | `stable` | `main` or stable |
| provider | `openrouter` (decode fallback: from baseURL or `custom`) | |
| paired / pairingSeal | false / "" | Telegram pairing |
| providerConfigured | false | |
| internet | true | NIC + egress guard |
| autoApprove | true | `approvals.mode off` |
| reviewReports, autoSpeed, telegramFastPath, chatGPTWebSocket | true | |
| telegramRouterOnDevice | false | |
| fastModel, effort, verbosity, serviceTier, embeddingModel | "" | lanes: fast = fastModel or model + effort low; deep = model + high |
| providerModels | `{}` | |
| vmServers | `[]` | `{id, command, args, secrets}`; id `^[a-z0-9][a-z0-9_-]{0,31}$`, no `__` |
| retiredVMServers | `[]` | unset from Hermes |
| customProviders | `[]` | |
| vmLocation | "" | external storage root |
| agentVersion / agentCommit | "" | desired Hermes after an update |
| autoUpdateAgent | false | |
| agentFailedVersion | "" | |
| lockdown / lockdownRestore | false / nil | |
| gatewayBlocked | false | guardian integrity block |

### 4.2 App data dir (`HarnessPaths`; macOS `~/Library/Application Support/AgentHarness`, mode 0700;
`AGENT_HARNESS_HOME` overrides in DEBUG). Storage root = `vmLocation` or the same dir.
| Path | Purpose |
|---|---|
| `config.json` | settings |
| `journal.log` | activity log (all guest `harness-log` lines too) |
| `usage.json` | LLM request counter |
| `sessions.json` | chat -> Hermes session map (reset with disk; generation hash of SOUL+tool names) |
| `tasks.json`, `pending-requests.json`, `incidents.json`, `evals.jsonl` | background tasks, queued requests, incidents, evals |
| `plugins.json`, `toolbox.json`, `disk-plugins-pending.json`, `default-plugin-retries.json` | plugin state |
| `hermes-release.json` | GitHub release cache |
| `harness.lock` | instance lock |
| `agent.sock` | client socket for Telegram (host-side) |
| `telegram-permissions.json`, `mac-permissions.json`, `remembered-answers.json`, `guard-windows.json`, `guard-exposures.json` | policies / guard state |
| `memory.json`, `memory-vectors.json`, `deep-memory.json`, `app-usage.json` | host-side memory |
| `widgets/` | widget library; `recipes.json`, `tool-learning.json` |
| others | `agents.json automations.json goals.json groups.json hooks.json hook-inbox.json integrations.json loops.json mcp.json missions.json phone.json timers.json telegram-bot.json telegram-phrases.json dictation.json google-oauth.json seals/ updates/` |
| `cache/debian-genericcloud-arm64.tar.xz`, `cache/SHA512SUMS` | image cache (moves with storage) |
| `vm/base.raw` | clean snapshot |
| `vm/disk.raw` | live disk |
| `vm/seed.iso` | cloud-init seed |
| `vm/efi-variables`, `vm/machine-identifier` | EFI / VZ identity |
| `vm/console.log`, `vm/console.previous.log` | serial console (crash/disk detection) |
| `vm/running` | crash marker (3.2) |
| `vm/disk-before-reset.raw`, `vm/disk-before-update.raw`, `vm/agent-update-in-progress`, `vm/maintenance.raw` | copies |
| `vm/image.json` | `{"version": 2}` |
Corrupt JSON state files are renamed `<name>.unreadable-<ts>.<ext>` and start empty (`StateFile.load`).

### 4.3 Guest-side paths worth preserving
`/home/hermes/.hermes/` (Hermes install, config.yaml, SOUL.md, skills, plugins, logs, *.db), `~/.harness/`
(harness_mcp.py, harness_widgets.py, configured stamp, secrets.env 0600, *.md guides, plugins/, agent-update.*),
`~/.config/opencode/opencode.json`, `~/work`, `~/widgets`, `~/uploads`, `~/downloads`, `~/previews`, `~/images`,
`~/mac-files`, `/var/lib/harness/{addons,defaults,desktop,computer-use,browser-tool}`, `/opt/harness-*`,
`/var/lib/harness-guardian/` (incl. `gateway-blocked`), `/etc/harness-hindsight/`.

---

## 5. Windows / Docker mapping (recommendation)

### 5.1 Overall shape
```
Windows host app (proxy on 127.0.0.1:<P>, agent client)
        ^  TCP (host.docker.internal:<P>)          |  TCP 127.0.0.1:<A> (published by relay only)
        |                                          v
 [dictator-relay]  (alpine+socat, default bridge net, holds per-boot relay tokens)
        |  Unix sockets on a shared named volume  `dictator-sock:/run/harness` (no network needed)
        v
 [dictator-agent]  --network none (internet off)  |  bridge net + NET_ADMIN (internet on)
```
Use **Unix sockets on a shared Docker volume as the vsock replacement**. Both containers run in the same WSL2 kernel,
so AF_UNIX works across them; the agent container needs no network interface at all when internet is off (exact
parity with "no NIC, vsock only"). Do not bind-mount a Windows folder for the sockets (AF_UNIX over the
Windows-path share is unreliable) and avoid Windows named pipes (not mountable into Linux containers).

Socket layout in `/run/harness` (volume):
| Socket | Created by | Replaces |
|---|---|---|
| `proxy.sock` | relay `socat UNIX-LISTEN:/run/harness/proxy.sock,fork,mode=666 TCP:host.docker.internal:<P>` | vsock 8080 (unprivileged) |
| `root/proxy.sock` (dir 0700 uid 0) | relay, forwards with a different token | vsock 8080 from source port <= 1023 (privileged) |
| `agent.sock` | agent `socat UNIX-LISTEN:/run/harness/agent.sock,fork TCP:127.0.0.1:8642` | vsock 8642 |
| `whisper.sock`, `tinyasr.sock`, `memory.sock` | agent socat to 8643/8644/8888 | plugin vsock ports |
Agent side keeps `socat TCP-LISTEN:8080,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:/run/harness/proxy.sock`, so every
guest URL (`http://127.0.0.1:8080/...`) stays unchanged. Root services (guardian, egress relay) change
`GuestGuardian.transport` to connect `AF_UNIX /run/harness/root/proxy.sock` instead of binding a reserved vsock port.
The relay publishes `-p 127.0.0.1:<A>:<A>` -> `UNIX-CONNECT:/run/harness/agent.sock` (and the plugin sockets).
Privilege marking: the relay injects a header (e.g. `X-Harness-Relay: <token>`; separate root token for the root
socket) — easiest with a tiny Python/Go relay rather than socat. The Windows proxy must reject requests without a
valid token, because unlike vsock, `127.0.0.1:<P>` is reachable by every Windows process. Rotate tokens per boot and
pass them to the relay via env (never into the agent container). Strip any client-supplied copy of the header.

Alternative (simpler, weaker): agent container on a `docker network create --internal dictator-int`, relay attached
to both `dictator-int` and the default bridge; agent reaches `relay:8080` over TCP. This gives the agent a NIC
(internal only) and loses the uid-based privileged split unless you add a second port + token.

### 5.2 Image (Dockerfile) — replaces cloud-init + harness-provision
- Base: `debian:trixie-slim` (Debian 13), **amd64** (upstream uses arm64 genericcloud; nothing in the scripts is
  arch-specific except the desktop kernel switch).
- Layer 1 (static): `apt-get install --no-install-recommends socat curl git ca-certificates libatomic1 nftables
  iptables xz-utils unzip python3 build-essential procps iproute2 tini` (python3/procps/iproute2 come with the cloud
  image but not with slim; `ss`, `ps`, `pkill`, `getent` are used by scripts). Replicate the apt tuning
  (`99harness`, no deb-src). `useradd -m -s /bin/bash hermes` (locked password). Copy static scripts
  (`harness-log`, `harness-bootstrap`, `harness-maintenance`, entrypoint).
- Layer 2 (network, as hermes): `ARG HERMES_TAG HERMES_COMMIT HERMES_CHANNEL=stable`;
  `curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/${HERMES_TAG}/scripts/install.sh -o /tmp/i.sh
  && bash /tmp/i.sh --non-interactive --skip-browser --skip-computer-use --channel ${HERMES_CHANNEL} --commit ${HERMES_COMMIT}`;
  the `~/.local/bin/hermes` symlink fallback; copy uv to `/usr/local/bin/uv`.
- Layer 3: opencode `curl -fsSL https://opencode.ai/install | bash -s -- --no-modify-path`, symlink
  `/usr/local/bin/opencode` (pin by using its version flag if available — upstream does not pin).
- Layer 4: warm-up: `hermes config set API_SERVER_KEY build-warmup && timeout 90 hermes gateway run &`, poll
  `:8642/health`, kill, `hermes config unset API_SERVER_KEY` (same failure greps). Skip the opencode proxy check and
  "prepare" step (bootstrap runs at first start anyway).
- Default plugins: either extra layers (toolbox apt/pip list; Hindsight needs PostgreSQL started inside the build —
  doable with `pg_ctlcluster` in one RUN) or keep the upstream runtime "background install" path. Recommended:
  `toolbox` as a layer (tag `dictator-agent:base`), deep memory as a separate optional image layer
  (`dictator-agent:base-memory`) because the model files come from the host (`/harness/models/*`) — copy them into the
  build context instead.
- Keep `/harness/bootstrap.sh` served by the host at runtime exactly as upstream: it is the whole config surface.
- Provisioning progress: `docker build --progress=plain` output can be mapped to the same `provision: ...` lines, or
  run provisioning as `docker run` (with setup CPU/RAM limits and the relay socket mounted so `harness-log` works)
  followed by `docker commit` — this reuses `harness-provision` almost verbatim (replace `/dev/hvc0` with stdout and
  drop `poweroff`/grub/modprobe/cloud-init lines). Label images `dictator.imageVersion=2`, `dictator.hermes=<tag>`.

### 5.3 Entrypoint / process supervision (replaces systemd)
systemd in Docker needs `--privileged` or `SYS_ADMIN` + rw cgroup mounts — that defeats the isolation goal. Use
`tini` as PID 1 and a small supervisor (s6-overlay v3, or a 100-line bash/python supervisor) with this order:
1. root: create `/run/harness` sockets side (agent.sock listener, `TCP-LISTEN:8080 -> proxy.sock` bridge).
2. root: wait for `GET /harness/ping` (30 s), fetch and run `/harness/maintenance.sh` (port the boot script: replace
   `systemctl`/`systemd-run`/unit files with supervisor services; drop grub/fsck/dmesg/zram/networkd parts).
3. root: start guardian and (internet on) egress relay + `nft -f rules.nft`; wait for readiness files.
4. if `/var/lib/harness-guardian/gateway-blocked` exists -> do not start the gateway (log the guardian line).
5. as hermes (`setpriv --reuid hermes --regid hermes --init-groups` or `gosu`): `harness-bootstrap`, then
   `exec hermes gateway run --replace` with the env from the unit; restart on exit after 5 s except exit code 78.
6. pipe gateway stdout/stderr through `sed 's/^/hermes: /' | harness-log` (replaces `harness-journal`).
7. background-install unit (`harness-background`) -> a supervised one-shot with `nice -n 10` and 3600 s timeout.
8. disk guard -> a loop every 10 min; OOM adjust loop as is (`/proc/<pid>/oom_score_adj` = 500 works without caps).
Container stop: `docker stop -t 20` (upstream grace is 20 s before force).

### 5.4 Network modes
- Internet OFF: `--network none`. Only the socket volume connects it. Matches upstream exactly.
- Internet ON: default bridge (or a dedicated `dictator-net` with ICC disabled) **plus `--cap-add NET_ADMIN`** so the
  nftables egress guard and uid-based redirect (`meta skuid "hermes"`) work inside the container's netns. Check the
  WSL2 kernel has `nf_tables`, `nft_redir`, `nf_nat`, `xt_owner` (Docker Desktop's kernel normally does; verify at
  first start and fall back to blocking the gateway, as upstream does). Keep DNS redirect to `:5353`; the upstream
  resolver is Docker's embedded DNS (`127.0.0.11`) on user-defined networks — note that the guardian's resolver step
  (mask systemd-resolved) becomes a no-op, but `egress.py upstream_resolver()` reading `/etc/resolv.conf` will get
  `127.0.0.11`, which the nft rule (`ip daddr != 127.0.0.0/8`) does not redirect — fine since the DNS relay forwards
  as root.
- Do NOT use `host.docker.internal` from the agent container itself: with internet on it would let the agent reach any
  Windows-localhost service; block it by nft (`ip daddr <host-gateway-ip> reject` for uid hermes is already covered
  by the TCP redirect, which asks the host — make the host deny its own address).
- Toggling internet = recreate the container (`docker rm` + `docker create` from the committed disk image, see 5.5)
  since network/caps can't change on a stopped container except via `docker network connect/disconnect` (that works
  for networks, but NET_ADMIN can't be added later — so always add NET_ADMIN, or recreate).

### 5.5 Disk / snapshot semantics
| Upstream | Docker |
|---|---|
| `base.raw` (clean snapshot) | image tag `dictator-agent:base` (+ label imageVersion) |
| `disk.raw` (live disk, survives restarts) | the container's writable layer: `docker create --name dictator-agent ...` once, then `docker start/stop`. Never `--rm`. |
| reset / clean snapshot | `docker rm dictator-agent` (+ delete `sessions.json`, `running`) then `docker create` from `:base` |
| `disk-before-reset.raw` (7 days) | `docker commit dictator-agent dictator-agent:before-reset` before rm (label with date; prune after 7 d). Put back = create container from that tag |
| `disk-before-update.raw` (24 h / first real turn) | `docker commit` -> `dictator-agent:before-update`; rollback = rm + create from it |
| plugin into base | run a maintenance container from `:base` with network, run `maintenanceScript`, `docker commit` -> new `:base` (old tag kept until success, like rename) |
| plugin into current disk | `docker exec` the maintenance script in the running/started container (needs network) or commit+recreate |
| `growDisk` / `diskGB` | **no direct equivalent**: overlay2 on WSL2 ext4 has no per-container quota (`--storage-opt size=` needs xfs+pquota). Either drop the limit, or keep the agent's mutable data in a size-limited volume, or enforce by the disk-guard thresholds against a per-container du. `df /` inside the container shows the whole WSL VHDX |
| recreate on config change (internet, cpus, memory) | `docker update --cpus --memory --memory-swap` works live for limits; network mode needs commit+recreate |
Caveat: `docker commit` excludes volumes and flattens nothing (each commit adds a layer; periodically `docker export | import` or rebuild to squash). If you prefer volumes, put `/home/hermes` + `/var/lib/postgresql` + `/opt/harness-*` + `/var/lib/harness*` in named volumes and snapshot them with a helper container (`tar` into a backup volume) — but plugins write all over the rootfs (apt), so the writable-layer + commit model maps better.
Storage move: Docker Desktop's data lives in its own WSL distro VHDX; "move VM storage" becomes Docker Desktop's
"Disk image location" setting (outside the app's control) — only `cache/` and exported tarballs can be moved.

### 5.6 Resource limits
`--cpus <config.cpus>` and `--memory <memoryMB>m --memory-swap <memoryMB*1.5>m` (no zram in containers; swap comes
from WSL2's swap file). Provisioning/maintenance containers: setup resources (`min(hostCPUs-1, 6)` CPUs,
`min(limit, 6144)` MB). Plugin minimums (4096 MB) still apply. `--pids-limit 4096`. The gateway memory caps
(`MemoryHigh=85% MemoryMax=92%` of the VM) have no in-container equivalent without cgroup delegation; the container
limit + `oom_score_adj` (-800 for the gateway needs `CAP_SYS_RESOURCE`; children at +500 work without) is the
approximation. Memory reclaim (balloon) is N/A: containers don't reserve RAM; rely on WSL2
`autoMemoryReclaim=gradual` in `%UserProfile%\.wslconfig`. Hindsight `MemoryMax=3G` and Whisper `MemoryMax=1200M` ->
supervise them with `prlimit --as` or accept the container-wide limit.

### 5.7 Health, crash recovery, logs
- Health: keep `GET /health` with bearer key over the relay port every 15 s; same thresholds (3 -> "not responding",
  8 -> restart container). Boot readiness 180 s, 3 restarts then fail.
- Crash marker `vm/running`: keep exactly the same file logic; "clean snapshot" = recreate from `:base`.
- Console: `docker logs -f --timestamps dictator-agent > vm\console.log` (rotate to `console.previous.log` per start).
  Kernel panic / ext4 read-only detection doesn't apply; instead watch `docker inspect` `State.OOMKilled`, exit code,
  and `docker events` (`die`, `oom`).
- Docker Desktop not running / WSL2 stopped: treat like the missing-drive state (phase failed, retry with BootRetry
  delays `[10, 30, 90]`).
- Instance lock: same idea on Windows with a named mutex or `LockFileEx` on `%LOCALAPPDATA%\Dictator\harness.lock`.

### 5.8 Pitfalls / things to rework
1. **Guardian cgroup taint windows** (`/sys/fs/cgroup/harness-taint`, `cgroup.freeze`, `cgroup.kill`) need a writable
   cgroup v2 subtree; Docker mounts `/sys/fs/cgroup` read-only for unprivileged containers. Options: rework to
   per-window process-group tracking with SIGSTOP/SIGCONT/SIGKILL, or run with `--cgroupns=private` + a delegated rw
   cgroup (requires testing; `--privileged` is not acceptable). `kernel.yama.ptrace_scope=1` can't be set from inside
   (sysctl is host-wide) — Docker's default seccomp/no CAP_SYS_PTRACE already blocks cross-user ptrace.
2. **Privileged vs unprivileged guest callers**: vsock source-port trick has no TCP analog — use the root-only Unix
   socket + relay token (5.1). Also authenticate everything since Windows localhost is shared.
3. `bootstrap.sh` contains the per-boot API key and is fetchable by any guest process; same as upstream, but the
   Hermes API is now behind a published Windows port — bind it to `127.0.0.1` only and keep the bearer key.
4. `vm_kill` uses `sudo -n kill` but no sudoers rule exists in the repo (likely broken upstream unless the Hermes
   installer adds one) — in Docker use a root helper via the supervisor instead.
5. Desktop plugin (X11/lightdm/kernel switch/virtio-gpu) has no container equivalent; would need Xvfb + noVNC.
6. `update-grub`, `modprobe`, `fsck.repair`, zram, `systemd-networkd` DHCP, `dmesg -w` — all must be dropped.
7. Line endings: generated scripts must be LF; Windows-side templating must not inject CRLF.
8. `docker commit` of a running container captures in-flight Postgres/SQLite files — always `docker stop` first
   (upstream also copies only stopped disks).
9. Image arch: provisioning on amd64 changes wheel availability (faster-whisper, onnx, hindsight wheels exist for
   amd64; fine), and `debian-13-genericcloud` niceties (growroot, cloud-init) disappear.
10. Agent updates inside the container keep working (they `git fetch` + rerun the installer in the writable layer);
    with internet off they fail upstream too — consider temporarily connecting a network for the update.

---

## 6. Could not determine
- Exact Hermes installer internals (where it puts uv/venv, whether it adds sudo for `hermes`), and Hermes' meaning of
  each `hermes config set` key — external repo, not vendored.
- How the guest file system is grown after `growDisk` truncation ("the VM expands its file system on boot"); likely
  cloud-image growroot in initramfs — not in this repo.
- `IntegrityWatch.script` (integrity.py) internals were not read in depth (snapshot/restore of startup files,
  `timeout = 20`).
- Contents of `ServerlessDeployProxy.routePrefix`, `LLMPolicy` rewriting details and `ActionBroker` long-poll
  semantics (host side, outside this area).
- Whether updates with `internet=false` are intentionally unsupported (no code adds a NIC for them).
