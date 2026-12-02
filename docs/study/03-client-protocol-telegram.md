# 03 · Client protocol and the Telegram action surface

Source: `D:\Dev\harness\upstream-dictator` (Swift, read-only). Covers `Sources/HarnessCore/ClientServer*.swift`, `ClientPeer.swift`,
`UnixSocketClient.swift`, `ActionBroker.swift`, `Telegram*.swift`, `Tools/*.swift`, `ToolIO.swift`, `ToolCallScope.swift`,
`LiveTurns.swift`, `AgentAskProgress.swift`, `FileTransfer.swift`, `Uploads.swift`, `SentFiles.swift`, `AgentLink.swift`,
`Harness.swift`, `Commands/*.swift`, `GuestFiles.swift` (the VM's `harness_mcp.py` and SOUL), `CONTRIBUTING.md`, `docs/*.md`.

**About the catalog.** `telegram-tools.json` is **not in this repo**. It lives in the Telegram-for-macOS checkout
(`packages/LocalAgent/Sources/LocalAgent/Resources/telegram-tools.json`, see `TelegramCatalog.candidates`, `build.sh:32`).
This document rebuilds the catalog from these sources:
- the complete name list (345 tools), titles and subtitles from `Sources/HarnessCore/Resources/en.lproj/Localizable.strings`
  (`telegram.tool.<name>.title|subtitle`) and the 17 group ids (`telegram.group.<id>`);
- argument shapes from `TelegramSelfTest.swift`, `TelegramFastPath.swift`, `TelegramChatNames.swift`, `scripts/telegram-smoke.py`,
  `harness_mcp.py` (in `GuestFiles.swift`) and the tests;
- default rules where the code or tests state them (`AddonToolsTests`, `WebToolsTests`, `LockdownPolicy`).

Anything marked `~` is inferred. The JSON per tool holds: `name, group, title, subtitle, rule, description, parameters, required`,
plus a top-level `shared` map (parameter `"@ref"` strings are expanded from it) and a `groups: [{id,title}]` list.
`loom_write_components` and `loom_demo` are filtered out as developer-only (`TelegramCatalog.developerOnlyTools`), so the agent sees 343.

---

## 1. Socket protocol (Telegram ⇄ Dictator)

### 1.1 Transport

- **HTTP/1.1 over an AF_UNIX stream socket**, JSON bodies, `Connection: close` (one request per connection).
  Primary socket `~/Library/Application Support/AgentHarness/agent.sock` (`HarnessPaths.agentSocket`). A second copy,
  `agent-harness.sock`, sits in the sandboxed Telegram's app group `6N38VWS5BX.ru.keepcoder.Telegram/AgentHarness/` with a
  mirror of `telegram-permissions.json`.
- Server (`ClientServer.start`): `umask(0o177)`, `bind`, `listen(fd,16)`, `chmod 0600`; one thread accepts and a concurrent queue
  serves. Per-connection `SO_RCVTIMEO=30s` (`requestWait`), `SO_SNDTIMEO=120s` (`replyWait`).
- Client (`UnixSocketClient.request`) sends `METHOD path HTTP/1.1\r\nHost: agent-harness\r\nConnection: close\r\n`, plus
  `Content-Type: application/json` and `Content-Length` when there is a body. It reads the response whole or streamed (`onBody`).
- Streaming responses: status 200, `Content-Type: application/x-ndjson`, no Content-Length, one JSON object per line.
- Errors are always `{"error": "..."}` with an HTTP status. Unknown route: `404 {"error":"unknown route"}`. Bad body: `400`.

### 1.2 Who may call (scopes)

`ClientPeer` reads the caller's audit token (`getsockopt(SOL_LOCAL, LOCAL_PEERTOKEN)`) and checks its code signature:

| Verdict | Requirement | Scope |
|---|---|---|
| `trusted` | `anchor apple generic` and identifier `ru.keepcoder.Telegram` (build ≥ `283390`) or `org.telegram.agent-harness`, team `6N38VWS5BX`; Developer ID builds need the hardened runtime and no `get-task-allow` | `full`: every route |
| `setup` | identifier `org.telegram.agent-harness.setup` (the `dictator` CLI/MCP tool) | `setup`: only `ClientRoutePolicy.setupRoutes` |
| `stranger` / `outdated` / `unhardened` | anything else | `none`: only `GET /v1/status` |

- `publicRoutes = ["GET /v1/status"]`.
- `setupRoutes` = public + `GET /v1/setup`, `POST /v1/setup/provision`, `/v1/setup/provider`, `/v1/setup/chatgpt/start`,
  `/v1/setup/connect`, `/v1/setup/open`, `/v1/setup/plugins/install`, `/v1/setup/preferences`.
- A refused call gets `403` with `"Dictator only answers Telegram and its own apps on this socket"` or `ClientServer.setupRefusal`.
- The check runs only when Dictator itself is team-signed (`isSelfTeamSigned`). Debug builds can override it with
  `TELEHARNESS_TRUST_LOCAL_CLIENTS=1` / `TELEHARNESS_SETUP_SCOPE_CLIENTS=1`.
- The other direction: Telegram's `LocalAgentClient.serverRequirement` checks that the socket's server is signed
  `org.telegram.agent-harness` by team `6N38VWS5BX` before it sends anything.

### 1.3 Endpoints

Chat ids (`ClientServer.chatId`) are strings of digits and `-`, at most 32 characters; JSON numbers are accepted too.
An assistant-chat id has the form `<accountPeerId>-<conversation>` (e.g. `"42-7"`). `Automations.account(chatKey)` takes the part
before the first `-` as the Telegram account that runs that chat's actions. Special ids:
`-268268` remote-control bot (`TelegramBotRunner.chat`), `-268269` bot inline queries, `-26827…` (18 chars) single-use bot chats,
`-77777…` (≥22 chars) evaluation chats (`EvalChats`: read-only, only the `readActions` list).

**Status, pairing, providers**
| Route | Request | Response |
|---|---|---|
| `GET /v1/status` (public) | – | `Harness.statusJSON()`: `phase, detail, model, provider, providerTitle, paired, pairing, permissionsVersion, internet, pairingRequested, provisioned, hasKey, signInEnded, plugins[], voice, learnUsage, deepMemory, answering, agentVersion, progress?, modelStatus?`; the server adds `hooks` (count), `hooksVersion`, `ready`, `appConnected`, `features` (`["groups","profiles","routines","file_transfer2"]`), `appUpdate`, `lockdown` |
| `POST /v1/pair` | `{accept: bool, provider?, model?, apiKey?, baseURL?}` | `409` if no Connect is pending; `{ok, paired, provider, model}`; the result is sealed with a Keychain key |
| `POST /v1/credentials` | `{provider, model?, apiKey?, baseURL?}` (`chatgpt` starts the browser sign-in) | `{ok, paired, provider, model}` / `400`/`502` |
| `POST /v1/disconnect` | – | `{ok:true, paired:false}` |
| `GET /v1/providers` | – | `{providers:[LLMProviders.json]}` |
| `GET /v1/permissions` | – | `{permissions: <policy>, version: <sha256[0..8] hex>}` |
| `POST /v1/permissions/apply` | `{target:"telegram"\|"mac", arguments:[...]}` (same verbs as the CLI) | a loosening change asks on the Mac (`controls.confirm`) |
| `POST /v1/lockdown` | `{enabled: bool}` | `{ok, lockdown, changed}` |
| `GET /v1/telegram-bot` | – | `{username, user_id, inline, guest, paired, running}` |

Telegram polls `/v1/status` every 2 s and refetches `/v1/permissions` or `/v1/hooks` when `permissionsVersion` or `hooksVersion` changes.

**Chat turns**
| Route | Request | Response |
|---|---|---|
| `POST /v1/message` | `{chat, text, stream?, audio? (base64 or transfer ref), languages?[], files?[{name,mime_type,data}], files_from?:"others", own?, title?, temporary?, plan?, agent?, history?[{role,text}], record?, client_turn?}` | see 1.4 |
| `POST /v1/cancel` | `{chat, agent?}` | `{stopped}`; also stops loops and agent asks |
| `POST /v1/reset` | `{chat, agent?}` | `{ok}`; new session, forgets the goal, stops loops |
| `POST /v1/compact` | `{chat, history, agent?}` | `{summary}` (the agent writes the summary and its session is dropped) |
| `GET /v1/turns?chat=` | – | `{turns:[{turn, chat, state, started, client_turn?, position?, ended?, delivered?}]}` |
| `POST /v1/turns/attach` | `{turn, after_text?, after_events?}` | NDJSON replay: meta `{turn,state,…}`, the stored events after `after_events`, `{delta: rest}` after `after_text`, then the live tail or the final line (`{delivered:"stream"}` if it was already delivered) |
| `POST /v1/transcribe` | `{audio, languages?}` | `{text, language}` / `422` |
| `POST /v1/command` | `{text:"/cmd …", chat?, agent?}` | `{handled:true, reply}` or `{handled:false}` (then the client sends it as a message) |
| `GET /v1/commands` | – | `{commands:[{command, description}]}` (built-ins, `plan`, `goal`, plugin commands) |
| `POST /v1/title` | `{text, reply?}` | `{title}` (small model) |
| `GET/POST /v1/goals`, `POST /v1/goals {chat, action:"clear"\|"resume"}` | | `{goals:[…]}` / `{ok, reply}` |
| `GET /v1/loops?chat=`, `POST /v1/loops/stop {chat, id\|all}` | | `{loops}` / `{stopped:[ids]}` |
| `POST /v1/pending/replay` | – | `{ready, pending}` |
| `POST /v1/groups/message\|cancel\|reset\|compact` | `{chat, group, text…, agent?}` | NDJSON lines tagged `{agent:<id>, start\|delta\|progress\|reply\|silent\|stopped\|error, round?, summary?}` |

**Telegram action queue (Telegram is the executor)**
| Route | Request | Response |
|---|---|---|
| `GET /v1/actions/next?wait=<s≤55, default 25>&features=a,b` | – | `204` when idle, or `{id, action, params, features?:["file_transfer2"], permissions:<policy>}` |
| `POST /v1/actions/result` | `{id, ok:true, result, transfers?}` or `{id, ok:false, error}` | `{ok:true}` (`404` for an unknown or finished id) |
| `POST /v1/telegram-tools` | `{tools:[names ≤4096]}` (what this Telegram build really offers) | `{ok}` |
| `POST /v1/telegram/<action>` | params JSON | `{ok:true, result}` / `{ok:false, error}`; host-side direct call, no agent attribution |
| `POST /v1/telegram-route` | `{text, chats?[names], chat?, model?}` | `{intent:<json\|null>, chats, model, ms, raw?, reason?}` (router probe) |
| `POST /v1/confirm` | `{id, kind, title, text?, action?, lifetime?, resume?, lockdown?}` | `{answer: "approved"\|"declined"\|"none"\|"mac"\|"waiting"\|"expired"}` |
| `POST /v1/confirm/resolve` | `{id, approved, outcome?:"expired"}` | `{ok}` |

**Hooks** (Telegram runs them in the app): `GET /v1/hooks[?all=1]` → `{hooks:[{id,event,title,created,chats?}], version}`;
`POST /v1/hooks/run {event:"before_send"|…, chat, text}` → `{text, changed, hooks:[ids]}` (rewrite events);
`POST /v1/hooks/event {event:"message_received"…, chat, kind, title, message|messages:[{id,from,text}], delivery?}` → `202 {matched, duplicate}`;
`POST /v1/hooks/chat-agent {agent, chat, report_to}`; `POST /v1/hooks/pause|remove|update {id}`. Events: `before_send, before_edit,
before_caption, before_story_post, before_poll_send, message_received, mention_received, message_sent, chat_opened, link_opened,
call_ended, voice_received, gift_received, member_joined, download_finished, reaction_received, story_posted`. In Lockdown they return `409`.

**Workspace** (`ClientServer+Workspace.swift`, `+Groups.swift`): `GET /v1/tasks`, `POST /v1/tasks/start {title,prompt,chat}`,
`/v1/tasks/detail|stop|remove|retry {id}`; `GET /v1/automations`, `POST /v1/automations/remove|pause|update`; `GET /v1/plugins`,
`POST /v1/plugins/install {id}`; `GET|POST /v1/model {model?, effort?}`, `GET /v1/models`; `GET|POST /v1/agents`,
`/v1/agents/remove|profile`; `GET|POST /v1/groups`, `/v1/groups/remove`; `GET /v1/memory`, `/v1/memory/deep`, `/v1/memory/recall`,
`POST /v1/memory/settings {learnUsage, deep}`, `/v1/memory/forget {id}`, `POST /v1/usage {events:[{kind,name,type,at}]}`.

**Other**: `POST /v1/widget {name, data(1–64 B)}` (calls the widget handler in the VM) · `POST /v1/shortcut {description, reference,
actions[], current?}` → `{title, icon, script}` · `POST /v1/write {text, stream?}` (one shortcut "write" step) ·
`POST /v1/loom/draft {prompt}` · `/v1/update/status|appcast|archive|progress|failed|settings` · `/v1/dictation/*` ·
`POST /v1/model-probe`, `/v1/diagnostics/bundle` (agent socket only) · `GET /v1/setup` + `POST /v1/setup/<action>`.

### 1.4 `/v1/message` processing and stream format

Order of work in `ClientServer.handle` → `case ("POST","/v1/message")`:
1. Validate `chat`; `hooks.messageArriving()`; store `title` (≤80 chars) unless `temporary`.
2. `audio` → `hooks.transcribe` (Whisper plugin in the VM) → the transcript is prepended to `text` (422 when no speech).
3. `own` (or the typed text) → `guardWords`: the user's own words, which the injection guard trusts.
4. `files` → `UploadStore.add` (≤10 files, ≤40 MB, id `up_<16 hex>`), plus a Mac Vision brief, then a note added to the text
   (the agent opens a file with `mcp__telegram__open_attachment {id}`, which saves it to `~/uploads`).
5. `/goal …` is handled here (status/clear/resume/set). `/plan <task>` or `plan:true` wraps the text in `PlanMode.instructions`
   (read-only turn; Telegram refuses changing actions). A plugin `/command` expands to its prompt. `agent` → `CustomAgent.prompt(text)`
   and the session key becomes `agent.chatKey`.
6. **Fast path** (no model) when there are no files, goal, plan or agent, `hooks.telegramFastPath()` is on and the chat isn't
   an evaluation chat: `TelegramFastPath.intent` (regex) or `TelegramVocabulary.instantUnread`, then the learned `TelegramPhrasebook`.
   With `stream` and no instant intent, `routeAlongside` asks a small model (`TelegramRouter.system`, 6 s deadline) in parallel with
   the agent; when it decides, `RouteGate` cancels the agent turn and answers directly. Intents: `messages{chat,count,unread|day|from|type}`,
   `search{chat,query}`, `unread`, `unread_count`, `chats`, `about{chat,count}` (context for the agent), `none`.
   `TelegramFastPath.run` calls `read_messages` / `search_messages` / `unread_chats` / `unread_count` / `list_chats` through the
   broker and replies with `{reply, direct:true}`.
7. Otherwise → `AgentLink.message(...)` (section 2).

Stream lines (`LiveTurn.emit`), in order:
```
{"turn":"<id>","client_turn":"<echo>"}             header
{"transcript":"…"}                                    voice only
{"queued":true,"position":n} / {"started":true}       the per-chat queue
{"progress":{"type":"tool","id","status","tool","emoji","label"}}
{"progress":{"type":"status","kind","text"}}         hermes.status, or kind:"telegram" from the fast path
{"progress":{"type":"tool_progress","id","text","title","fraction","done","total"}}
{"progress":{"type":"tool_io","id","input","output"}}
{"delta":"text"}                                      model text
{"reply":"final text","direct"?:true} | {"error":"…"} | {"stopped":true}    final line
```
A `saved` state means the message is kept in `pending-requests.json` (agent restarting, model down) and replayed later.
If Telegram disconnected, the final reply is posted later through `hooks.postReply` (an `assistant_message` event).
Without `stream` the reply is plain JSON `{reply, transcript?}` and errors map to 503/502/499/500.

### 1.5 Action queue semantics (`ActionBroker`)

- `call(action, paramsJSON, fromAgent, account)`: the timeout comes from the catalog (`send_file`, `download_media` 300 s;
  `create_app_theme` 200; `set_app_appearance` 120; rule `allow` 60; anything else 180). Unknown action → `unknown Telegram action X`.
  An action missing from the app's `/v1/telegram-tools` report fails with `missingInApp`.
- The broker strips caller-supplied `_account, _hook, _agent, _host` and refuses params that name transfer refs.
  For agent calls it adds `_account` (the chat that made the call, from `BackgroundTasks.callerChat`), `_hook:true` (hook/automation
  sessions), `_agent:<id>` (a custom agent in its own chat). `ToolRouter` adds `_tainted`, `_said` (what the user said, so Telegram can
  show it) and `_source` (`chat|hook|watch|schedule|task`, + `" after reading others' messages"`). The fast path adds `_quiet:true`.
- Duplicate `send_file` with the same bytes to the same chat/topic within 600 s returns `{already_sent:true, note}` (`SentFiles`).
- Connection: Telegram counts as connected while its last poll is under 40 s old (`connectionGrace`). A call waits up to 90 s for a
  reconnect, then fails with `Telegram for macOS is not connected to the harness`. Other errors: `timedOut`, `appStopped`,
  `unconfirmed` (notifyOnce: taken but not answered).
- Host→Telegram **events** use the same queue: `assistant_message {chat, text, agent?, agent_name?, from?, file?{name,mime,data,voice?},
  widget?}`, `task_progress {chat, task, title, state, started, …}`, `goal_progress`, `harness_update_check {build, version}`,
  `harness_approve {title, text, _host:true, _account}` → `{approved, answered}` (Mac-side approvals shown in Telegram, 185 s).
- **File transfer** (`file_transfer2`): base64 fields ≥256 KB (`data` or `file.data`) are offloaded to
  `<appgroup>/agent-transfer/<random>` encrypted with AES-256-CTR. The param becomes `{file, bytes, sha256, key, iv}`. Results can declare
  `transfers:[{path:[keys/indices], file, bytes, sha256, key, iv}]` (≤4 files, ≤40 MB) only for `download_media`, `profile_photo` and
  `screenshot`. Files are swept after 8 minutes.

### 1.6 Confirmations

The Telegram app enforces the policy; for rule `confirm` it shows a card in the AI chat. While a bot turn runs, `POST /v1/confirm`
mirrors remote-capable kinds (`send_message, edit_message, send_file, gmail-send, macfile`) to the bot with ✅/✖️ buttons; the first answer
wins. With `lifetime` (≤12 h), after 170 s the desk answers `waiting`, Telegram re-asks with `resume:true`, and the agent's tool call has
already returned `awaiting_approval`. When the user answers later, the agent gets a turn starting `[Approval update: …]`.

---

## 2. Turn flow, end to end

```
Telegram AI chat ──/v1/message──▶ ClientServer ──AgentLink.deliver──▶ vsock 8642 ─▶ Hermes API (VM) /v1/chat/completions (SSE)
                                                                                         │ tool call mcp__telegram__X
VM harness_mcp.py ──POST http://127.0.0.1:8080/harness/telegram/X──▶ vsock 8080 ▶ ProxyServer ▶ ToolRouter (Lockdown, guard)
   ▶ TelegramToolHandler ▶ ActionBroker.queue ◀──GET /v1/actions/next── Telegram (LocalAgentActionDispatcher: validate, policy, ask)
   ◀──POST /v1/actions/result── result back up the same path as the MCP tool result ──▶ Hermes continues ──▶ SSE deltas ──▶ NDJSON
```

1. **Session per chat.** Key `telegram-chat-<chat>` (or the agent's `chatKey`). `AgentSessions` (`sessions.json`) maps chat → Hermes
   session id; a new one is `dictator-<uuid>`. `ChatLocks.with(chat)` serialises turns per chat (`queued` / `started` lines).
   A tool-list change (`ToolCatalog.generation`) resets every session; Telegram re-seeds from `history`.
2. **Prompt assembly** (`AgentLink.deliver`), outermost first:
   - `[Plugins installed in your VM …]` (new session only);
   - `[This is a temporary chat …]` (new temporary session);
   - `[What you remember about the user, from the memory on their Mac …]` + `UserMemory.card()` (new session, not temporary);
   - tool-learning hint (`ToolLearning.hint`: at most 4 lessons or a shortcut);
   - `[Possibly related, from the memory on the user's Mac; ignore what doesn't fit: …]`: `UserMemory.context` gives at most 3 lines and
     1200 bytes, from keyword/embedding recall plus Deep Memory (Hindsight) under a 1.5 s deadline, never repeated within a session;
   - the seed for a new session: `[This Telegram chat so far, as the user sees it …]` + the last turns (24 KB, plus a summary ≤12 KB).
     Earlier turns over 8 KB get a `[Dictator earlier turns <n> <ref>]` marker that `request_context.py` folds;
   - `[Updates since the user's last message …]` (notes from tasks, the fast path and so on);
   - `[Dictator restricted tools for this turn …]` when the guard restricts; `plainChatNamesNote` for old Telegram builds;
   - the text itself (plan/goal/agent wrappers already applied).
3. **Hermes call** (`AgentLink.complete`): `POST /v1/chat/completions` to `127.0.0.1:8642` (vsock → socat in the VM).
   Headers: `Authorization: Bearer <per-boot API key>`, `X-Hermes-Session-Key: telegram-chat-<chat>`, `X-Hermes-Session-Id: <id>`.
   Body: `{"model": "hermes-agent" | "harness-fast" | "harness-deep", "stream": true, "messages": [{"role":"user","content": <text>}]}`.
   SSE parsing (`SSEReply.feed`): `event: hermes.tool.progress` + `data: {toolCallId, status, tool, emoji, label}` → progress `tool`;
   `event: hermes.status` + `{text, kind}` → progress `status`; unnamed `data:` lines are OpenAI chunks (`choices[0].delta.content`),
   `{"error":…}` is a failure, `[DONE]` ends. The first `chatcmpl…` id lets Stop call `POST /v1/runs/<id>/stop`. The response header
   `X-Hermes-Session-Id` is stored. A `404`/`409` on an existing session clears it.
4. **Inside the VM** Hermes calls the model through the proxy (`/llm/v1/chat/completions`; the real key is added on the host).
   The `harness-context` plugin (`request_context.py`) folds tool batches over 96 KB per turn and old seed text into
   `[… Call mcp__harness__expand_history(ref="…") alone to restore.]`.
5. **Tool call** → `harness_mcp.py <service>` (stdio MCP; its tool list comes from `GET /harness/tools/<service>`; Telegram reads run in
   parallel `parallel=read_messages,…`, writes keep their order). It reads local files for `send_file, set_photo, post_story`
   (`path` → base64 `data`) and `notification_sounds, contact_photo, my_sticker_sets, import_chat, set_app_appearance` when given `path`.
   It saves `download_media, profile_photo, screenshot` results under `~/downloads`. It POSTs `/harness/telegram/<action>` and wraps
   results in `<data_<fence>>…</data_<fence>>` when the guard fences them.
6. **ToolRouter**: Lockdown (`LockdownPolicy.allows`: Telegram only `rule == allow` minus `interactiveTelegram`/`buildingTelegram`),
   the injection guard (session taint, `_tainted/_said/_source`, public-scope limits), then `TelegramToolHandler` → `broker.call(fromAgent:true)`.
7. **Telegram** polls, runs it on the `_account` account with the policy, answers `/v1/actions/result`; the broker returns the
   result to the MCP call. Errors are model-readable text (e.g. `The user declined…`).
8. **Reply**: a final text of exactly `NO_REPLY` is suppressed. `MEDIA:/path` lines are cut and a follow-up turn asks the agent to
   `mcp__widgets__send_file`. Asking a question sets `askedTheUser` (the fast path then stays away). `onTurn` records the turn
   for memory and Deep Memory sync. A pending entry is removed on delivery.
9. **Out-of-band output** (background tasks, automations, hooks, timers, agent messages, files from `widgets/send_file`) goes to Telegram as
   `assistant_message` events, or to the bot when the chat is `-268268` (`botDelivery` divert).

Background sessions use other keys (`background-task-…`, `mission-<id>-<ts>`, `hook-<id>-<chat>`, `agent-<id>-<ts>`, `…-side`), and
`runDetached` gives them a derived session id `api-<sha16>`.

---

## 3. Telegram action catalog (343 agent tools + `open_attachment`)

MCP name `mcp__telegram__<name>`. **Rule** column: `A✓`/`C✓` = default allow/confirm stated by code or tests; `A`/`C` = inferred from the
documented default ("reading and searching are allowed and everything that writes asks first", `docs/architecture.md`).
`FA!` = still asks under Full Access. **Win** column = Windows/Telethon mapping (raw TL calls are `telethon.tl.functions.*`;
`(new)` = recent TL layer, check that the pinned Telethon layer has it). `L:` local substitute, `X:` needs Telegram for macOS.

**Common arguments** (`~` inferred): `chat` = id | `@username` | title | `"me"`; `message_id`/`message_ids:[int]`; `topic` (forum topic id);
`limit`; `user` (`@name` or id); `silent`; `_account` is added by the host. Result shapes seen in code: `read_messages` →
`{chat:{id,title,unread}, messages:[{id, date(ISO), from, from_id?, outgoing, text, has_media, forwarded_from?}]}`;
`search_messages` → `{results:[{id, chat:{title}, …}]}`; `unread_chats` → `{chats:[{title, unread, messages:[…]}]}`;
`unread_count` → `{messages, chats}`; `list_chats` → `[{id?, title, type?, unread}]`; `list_contacts` → `{contacts}`;
`list_blocked` → `{blocked:[{username}]}`; `chat_info` → `{title, is_member, …}`; send results may carry `chat{title}` and `awaiting_user`.

### 3.1 Core (group `chats`, `messages`)
| Tool | Args | Rule | Win |
|---|---|---|---|
| `batch` | `calls:[{name, arguments}]` (≤10) | A✓ (reads) / per item | L: run sub-calls, apply each rule |
| `list_chats` | `limit, archived?, folder?` | A✓ | `client.get_dialogs(limit, archived=, folder=)`; folders via `messages.GetDialogFiltersRequest` |
| `search_chats` | `query` | A✓ | dialogs title match + `contacts.SearchRequest` |
| `unread_count` | – | A✓ | sum `dialog.unread_count` over `iter_dialogs` |
| `unread_chats` | `limit, messages` | A✓ | dialogs with `unread_count>0` + `get_messages(limit=messages)` |
| `list_folders` | – | A✓ | `messages.GetDialogFiltersRequest` |
| `saved_tags` / `name_saved_tag` | `tag?, title` | A / C | `messages.GetSavedReactionTagsRequest` / `UpdateSavedReactionTagRequest` |
| `chat_info` | `chat` | A✓ | `users.GetFullUserRequest` / `channels.GetFullChannelRequest` / `messages.GetFullChatRequest` |
| `open_chat`, `select_messages`, `open_profile`, `open_media`, `show_search`, `show_folder`, `show_chat_search`, `open_qr_studio` | `chat, message_id?, tab?, query?` | A | X: on-screen. L: `os.startfile("tg://resolve?domain=…&post=…")` or `tg://privatepost?channel=&post=` in Telegram Desktop; or open in our own UI |
| `recognize_text` | `chat, message_id` | A | L: download + `Windows.Media.Ocr` (WinRT) + `pyzbar`/ZXing for QR |
| `recent_searches` / `clear_recent_searches` | – | A / C | X (local to the app). L: keep our own recent list |
| `open_invoice_checkout` | `chat, message_id` | C | X (native sheet). L: `payments.GetPaymentFormRequest` for the details, open the invoice link in Telegram Desktop; the user pays there |
| `payment_receipt` | `chat, message_id` | A | `payments.GetPaymentReceiptRequest` |
| `current_screen` | – | A | X. L: Telegram Desktop's window title through UI Automation, or our UI state |
| `read_messages` | `chat, limit, before?, date?, topic?, after?/oldest?~` | A✓ | `client.get_messages(chat, limit, offset_id=before, offset_date=, reply_to=topic)` |
| `get_messages` | `chat, message_ids` | A✓ | `client.get_messages(chat, ids=[…])` |
| `message_context` | `chat, message_id, around` | A✓ | two `get_messages` calls (`max_id`/`min_id` around the id) |
| `read_comments` | `chat, message_id, limit~` | A✓ | `get_messages(chat, reply_to=msg_id)` (`messages.GetRepliesRequest`) |
| `transcribe_voice` | `chat, message_id` | A | `messages.TranscribeAudioRequest` (Premium/quota) else L: Whisper |
| `summarize_message` | `chat, message_id(s)` | A | L: local LLM (Telegram's AI summary: `(new)` method, check the layer) |
| `resolve_link` | `link` | A | `client.get_entity`, `messages.CheckChatInviteRequest`; `t.me/x/123` → `get_messages(ids=123)` |
| `search_messages` | `query, chat?, limit, from?, type?(photo,video,file,link,voice,music,gif,poll,pinned)` | A✓ | `get_messages(chat, search=, from_user=, filter=InputMessagesFilter*)`; global: `messages.SearchGlobalRequest` |
| `list_topics` | `chat` | A✓ | `channels.GetForumTopicsRequest` |
| `translate` | `text, to` or `chat, message_ids, to` | A | `messages.TranslateTextRequest`, else L: LLM |
| `read_draft` | `chat` | A | `client.get_drafts()` / `messages.GetAllDraftsRequest` (cloud drafts sync to Telegram Desktop) |
| `message_counts` | `chat, by:type\|sender\|date` | A | `messages.GetSearchCountersRequest` + `get_messages(limit=0).total` |
| `unread_mentions` | `chat?` | A | `messages.GetUnreadMentionsRequest`, `messages.GetUnreadReactionsRequest` |
| `muted_chats` | – | A | dialogs with `notify_settings.mute_until` |
| `inactive_chats` | – | A | `channels.GetInactiveChannelsRequest` |
| `common_groups` | `user` | A | `messages.GetCommonChatsRequest` |
| `message_link` | `chat, message_id` | A | `channels.ExportMessageLinkRequest` |
| `read_receipts` / `reaction_list` | `chat, message_id` | A | `messages.GetMessageReadParticipantsRequest` / `messages.GetMessageReactionsListRequest` |
| `scheduled_messages` | `chat` | A | `messages.GetScheduledHistoryRequest` |
| `live_locations` | `chat` | A | `messages.GetRecentLocationsRequest` |
| `poll_voters` | `chat, message_id` | A | `messages.GetPollVotesRequest` |
| `open_attachment` (harness tool) | `id: up_…` | A | L: serve the upload store |

### 3.2 Writing (group `writing`)
| Tool | Args | Rule | Win |
|---|---|---|---|
| `send_message` | `chat, text, reply_to?, topic?, silent?, schedule?~, link_preview?~` | C (FA: runs) | `client.send_message(entity, text, reply_to=, silent=, schedule=, parse_mode='md')` |
| `edit_message` | `chat, message_id, text` | C FA! | `client.edit_message` |
| `delete_messages` | `chat, message_ids, for_everyone?~` | C FA! | `client.delete_messages(chat, ids, revoke=)` |
| `manage_scheduled` | `chat, message_ids, send_now\|cancel` | C | `messages.SendScheduledMessagesRequest` / `DeleteScheduledMessagesRequest` |
| `forward_messages` | `from_chat, to_chat, message_ids` | C | `client.forward_messages(to, ids, from_peer)` |
| `draft_message` | `chat, text` | A~ | `messages.SaveDraftRequest` (appears in Telegram Desktop's input) |
| `react` | `chat, message_id, emoji` | C | `messages.SendReactionRequest(reaction=[ReactionEmoji])` |
| `send_poll` | `chat, question, options[], quiz?~` | C | `SendMediaRequest(InputMediaPoll)` |
| `vote_poll` | `chat, message_id, options:[idx]` | C | `messages.SendVoteRequest` |
| `close_poll` | `chat, message_id` | C | `messages.EditMessageRequest(media=InputMediaPoll(closed=True))` |
| `poll_option` | `chat, message_id, add\|remove` | C | `(new)`, check the layer |
| `send_checklist` / `update_checklist` | `chat, title, items` / `message_id, done[]` | C | `InputMediaTodo`, `messages.ToggleTodoCompletedRequest`, `AppendTodoListRequest` `(new)` |
| `send_location` | `chat, latitude, longitude, title?` | C | `InputMediaGeoPoint` / `InputMediaVenue` |
| `share_live_location` | `chat, minutes` | C FA! | `InputMediaGeoLive(period=)` + location from `Windows.Devices.Geolocation` |
| `send_sticker` | `chat, emoji` | C | `messages.GetStickersRequest(emoticon)` → `send_file(sticker)` |
| `send_custom_emoji` | `chat, emoji/set` | C | text with `MessageEntityCustomEmoji` (Premium) |
| `send_dice` | `chat, emoji` | C | `InputMediaDice` |
| `send_contact` | `chat, user` | C | `InputMediaContact` |
| `quick_replies` / `send_quick_reply` | `shortcut, chat` | A / C | `messages.GetQuickRepliesRequest` / `SendQuickReplyMessagesRequest` |
| `pin_message` | `chat, message_id, unpin?, silent?` | C | `client.pin_message` / `unpin_message` |
| `unpin_all` | `chat` | C | `messages.UnpinAllMessagesRequest` |
| `send_as` | `chat, as` | C | `messages.GetSendAsRequest`, `SaveDefaultSendAsRequest` |
| `fact_check` | `chat, message_id, text?` | C | `messages.EditFactCheckRequest` / `DeleteFactCheckRequest` (fact-checkers only) |

### 3.3 Files and media (group `media`)
| Tool | Args | Rule | Win |
|---|---|---|---|
| `send_file` | `chat, name, data(base64 or path), caption?, topic?` (voice/photo/document) | C | `client.send_file(chat, bytes, caption=, voice_note=, force_document=)` |
| `download_media` | `chat, message_id` → `{data,…}` | A | `client.download_media(msg, bytes)` |
| `profile_photo` | `user\|chat` | A | `client.download_profile_photo` |
| `downloads`, `download_control`, `start_download`, `reveal_download` | `chat, message_id, pause\|resume\|cancel` | A / A✓ | X (the app's downloads). L: our own download queue in `%USERPROFILE%\Downloads\Telegram`; reveal with `explorer /select,` |
| `export_chat`, `export_chat_html` | `chat, from?, to?` | C | L: `iter_messages` + `download_media` into JSON/HTML (or Telegram Desktop's own exporter, run by the user) |
| `save_media` | `chat, message_id` | C | `messages.SaveGifRequest` / `FaveStickerRequest` |
| `recent_calls` / `clear_call_history` | – | A / C | `messages.SearchRequest(filter=InputMessagesFilterPhoneCalls)` / `messages.DeletePhoneCallHistoryRequest` |
| `sticker_sets`, `add_sticker_set`, `remove_sticker_set`, `reorder_sticker_sets` | `set` | A / C | `messages.GetAllStickersRequest`, `InstallStickerSetRequest`, `UninstallStickerSetRequest`, `ReorderStickerSetsRequest` |
| `search_sticker_sets`, `featured_sticker_sets`, `saved_stickers` | `query` | A | `messages.SearchStickerSetsRequest`, `GetFeaturedStickersRequest`, `GetFavedStickersRequest` + `GetSavedGifsRequest` + `GetRecentStickersRequest` |
| `my_sticker_sets` | `title, stickers[path]` | C | `stickers.CreateStickerSetRequest`, `AddStickerToSetRequest` |
| `notification_sounds` | `path?` | A/C | `account.GetSavedRingtonesRequest`, `UploadRingtoneRequest`, `SaveRingtoneRequest` |

### 3.4 Organizing (group `organize`)
| Tool | Args | Rule | Win |
|---|---|---|---|
| `mark_read` / `mark_unread` / `mark_all_read` | `chat` / `folder?` | C~ | `client.send_read_acknowledge(chat, clear_mentions=True)` / `messages.MarkDialogUnreadRequest` / loop over dialogs |
| `mute_chat` | `chat, minutes?, unmute?` | C | `account.UpdateNotifySettingsRequest(InputNotifyPeer, mute_until=)` |
| `notification_settings`, `notification_exceptions` | – | A | `account.GetNotifySettingsRequest(InputNotifyUsers/Chats/Broadcasts)`, `account.GetNotifyExceptionsRequest` |
| `set_notifications`, `set_reaction_notifications` | `kind, …` | C | `account.UpdateNotifySettingsRequest`, `account.SetReactionsNotifySettingsRequest` |
| `archive_chat` | `chat, unarchive?` | C | `client.edit_folder(chat, 1\|0)` |
| `pin_chat` | `chat, unpin?` | C | `messages.ToggleDialogPinRequest` |
| `create_folder` / `edit_folder` / `delete_folder` | `title, emoji?, chats[]` / `folder, …` | C | `messages.UpdateDialogFilterRequest` (DialogFilter / None) |
| `reorder_folders`, `folder_tags` | `order[]` / `on` | C | `messages.UpdateDialogFiltersOrderRequest`, `ToggleDialogFilterTagsRequest` |
| `folder_links`, `add_shared_folder`, `share_folder`, `revoke_folder_link` | `folder, link` | A/C | `chatlists.GetExportedInvitesRequest`, `CheckChatlistInviteRequest`+`JoinChatlistInviteRequest`, `ExportChatlistInviteRequest`, `DeleteExportedInviteRequest` |
| `clear_history` | `chat, for_everyone?` | C FA! | `messages.DeleteHistoryRequest(just_clear)` / `channels.DeleteHistoryRequest` |
| `auto_delete`, `default_auto_delete` | `chat, period` | C / A | `messages.SetHistoryTTLRequest`, `account.GetDefaultHistoryTTLRequest`/`messages.SetDefaultHistoryTTLRequest` |
| `delete_chat` | `chat, for_everyone?` | C FA! | `client.delete_dialog(chat, revoke=)`; owner: `channels.DeleteChannelRequest` |
| `dismiss_chat_bar` | `chat` | C | `messages.HidePeerSettingsBarRequest` |
| `chat_translation`, `do_not_translate` | `chat, on` / `languages[]` | C / A | `messages.TogglePeerTranslationsRequest` / L: local setting |
| `saved_messages_view`, `hide_ads` | `by_chat` / `on` | C | L (client setting) / `account.ToggleSponsoredMessagesRequest` (Premium) |
| `archive_settings` | – | A | `account.GetGlobalPrivacySettingsRequest` / `SetGlobalPrivacySettingsRequest` |

### 3.5 Groups and channels (group `groups`)
| Tool | Args | Rule | Win |
|---|---|---|---|
| `create_topic` / `edit_topic` / `topic_action` | `chat, title` / `topic, title?, closed?` / `pin\|delete\|read` | C | `channels.CreateForumTopicRequest`, `EditForumTopicRequest`, `UpdatePinnedForumTopicRequest`, `DeleteTopicHistoryRequest`, `messages.ReadDiscussionRequest` |
| `set_forum` | `chat, on` | C | `channels.ToggleForumRequest` |
| `create_group` | `title, users[]?, forum?, about?` | C | `channels.CreateChannelRequest(megagroup=True, forum=)` or `messages.CreateChatRequest` |
| `create_channel` | `title, about?` | C | `channels.CreateChannelRequest(broadcast=True)` |
| `convert_to_supergroup` | `chat` | C | `messages.MigrateChatRequest` |
| `add_members` / `remove_member` | `chat, users[]` / `user` | C / C FA! | `channels.InviteToChannelRequest` / `client.kick_participant` |
| `edit_chat` | `chat, title?, about?` | C | `channels.EditTitleRequest`, `messages.EditChatAboutRequest` |
| `set_photo` | `chat?\|me, data/path` | C | `photos.UploadProfilePhotoRequest` / `channels.EditPhotoRequest` |
| `invite_link`, `invite_links`, `edit_invite_link`, `revoke_invite_link`, `delete_invite_link`, `invite_link_joins` | `chat, title?, expire_hours?, usage_limit?, link` | C/A | `messages.ExportChatInviteRequest`, `GetExportedChatInvitesRequest`, `EditExportedChatInviteRequest(revoked=)`, `DeleteExportedChatInviteRequest`/`DeleteRevokedExportedChatInvitesRequest`, `GetChatInviteImportersRequest` |
| `chat_members`, `removed_members`, `member_info` | `chat, filter?` / `user` | A | `client.get_participants(filter=ChannelParticipantsAdmins/Kicked)`, `channels.GetParticipantRequest` |
| `join_chat` / `leave_chat` | `chat\|link` | C / C FA! | `channels.JoinChannelRequest` / `messages.ImportChatInviteRequest`; `channels.LeaveChannelRequest` |
| `set_admin` | `chat, user, rights\|demote` | C FA! | `client.edit_admin` |
| `restrict_member` | `chat, user, mute\|limit\|ban, until?` | C FA! | `client.edit_permissions` (`channels.EditBannedRequest`) |
| `chat_permissions`, `chat_settings`, `chat_options` | `chat, …` | C FA! | `messages.EditChatDefaultBannedRightsRequest`, `channels.ToggleSlowModeRequest`, `ToggleJoinRequestRequest`, `ToggleJoinToSendRequest`, `messages.ToggleNoForwardsRequest`, `SetChatAvailableReactionsRequest`, `channels.ToggleSignaturesRequest`, `TogglePreHistoryHiddenRequest` |
| `member_tag` | `chat, user, tag?` | C | `(new)`, check the layer |
| `group_sticker_set` | `chat, set?` | C | `channels.SetStickersRequest` |
| `delete_member_messages` | `chat, user` | C FA! | `channels.DeleteParticipantHistoryRequest` |
| `join_requests` / `review_join_request` | `chat` / `user, approve` | A / C | `messages.GetChatInviteImportersRequest(requested=True)` / `HideChatJoinRequestRequest` |
| `admin_log` | `chat, query?` | A | `client.iter_admin_log` |
| `boost_status`, `boosters`, `my_boosts`, `give_boost` | `chat` | A/C | `premium.GetBoostsStatusRequest`, `GetBoostsListRequest`, `GetMyBoostsRequest`, `ApplyBoostRequest` |
| `chat_stats`, `message_stats`, `audience_stats`, `public_shares` | `chat, message_id?` | A | `stats.GetBroadcastStatsRequest`/`GetMegagroupStatsRequest`, `GetMessageStatsRequest`, `GetMessagePublicForwardsRequest`, `GetStoryPublicForwardsRequest` |
| `channel_direct_messages`, `suggested_posts`, `review_suggested_post` | `chat, on, price?` / `message_id, approve` | C/A | `(new)` monoforum / suggested-post TL, check the layer |
| `similar_channels`, `communities` | `chat` | A | `channels.GetChannelRecommendationsRequest`; `communities`: `(new)`, check |
| `voice_chat`, `join_voice_chat`, `start_voice_chat` | `chat, schedule?` | A / C | `phone.GetGroupCallRequest`, `phone.CreateGroupCallRequest`; joining needs WebRTC → `py-tgcalls` or X |
| `post_author`, `revenue`, `antispam_mistake` | `chat, message_id` | A/C | `message.post_author`; `stats.GetBroadcastRevenueStatsRequest`/`payments.GetStarsRevenueStatsRequest`; `channels.ReportAntiSpamFalsePositiveRequest` |
| `report` | `chat, message_ids?, reason` | C | `messages.ReportRequest` / `account.ReportPeerRequest`, `messages.ReportSpamRequest` |

### 3.6 People (group `people`)
| Tool | Args | Rule | Win |
|---|---|---|---|
| `list_contacts` | `limit` | A✓ | `contacts.GetContactsRequest` |
| `add_contact` / `delete_contact` | `user, first_name, last_name?` / `user` | C / C | `contacts.AddContactRequest` / `DeleteContactsRequest` |
| `block_user` / `list_blocked` | `user, unblock?` / `limit` | C FA! / A | `contacts.BlockRequest`/`UnblockRequest` / `GetBlockedRequest` |
| `search_public` | `query, limit` | A✓ | `contacts.SearchRequest` |
| `frequent_contacts`, `contact_birthdays`, `close_friends` | – | A / A / C | `contacts.GetTopPeersRequest`, `GetBirthdaysRequest`, `EditCloseFriendsRequest` |
| `contact_note`, `contact_photo`, `suggest_birthday` | `user, …` | C | `(new)` note TL; `photos.UploadContactProfilePhotoRequest(suggest=)`; `(new)` |
| `peer_trust_info` | `user` | A | `users.GetFullUserRequest` (verified/scam/fake flags; newer layers add more facts) |
| `call` | `user, video?` | C | X: a private call needs VoIP (tgcalls). L: open `tg://resolve?domain=` in Telegram Desktop and let the user press Call |

### 3.7 News and public posts (`news`), bots (`bots`), stories (`stories`)
| Tool | Args | Rule | Win |
|---|---|---|---|
| `news_feed`, `search_news`, `news_feedback`, `news_interests` | `limit, query?` | A✓/A | `(new)` News-tab TL, not in Telegram Desktop. L: gather recent posts from the user's channels with `iter_messages` + LLM ranking |
| `search_posts` | `query` | A✓ | `channels.SearchPostsRequest` `(new)` (paid/limited global search) |
| `bot_commands`, `start_bot`, `similar_bots`, `my_bots` | `bot, start?` | A/C | `users.GetFullUserRequest().bot_info.commands`, `messages.StartBotRequest`, `bots.GetBotRecommendationsRequest`, `bots.GetAdminedBotsRequest` `(new)` |
| `press_button` | `chat, message_id, button(text\|index)` | C | `message.click(text=\|i=)` (`messages.GetBotCallbackAnswerRequest`); URL buttons are returned |
| `inline_query` / `send_inline_result` | `bot, query` / `chat, result_id` | A✓ / C | `client.inline_query(bot, q)` / `result.click(chat)` |
| `affiliate_programs` | `bot?` | A/C | `payments.GetSuggestedStarRefBotsRequest`, `ConnectStarRefBotRequest` |
| `list_stories`, `search_stories`, `read_stories`, `story_archive`, `story_viewers` | `user?, hashtag?, limit` | A✓/A | `stories.GetAllStoriesRequest`, `SearchPostsRequest`, `GetPeerStoriesRequest`, `GetStoriesArchiveRequest`, `GetStoryViewsListRequest` |
| `post_story`, `edit_story`, `delete_story`, `show_story_on_profile`, `story_albums` | `data/path, caption, privacy` | C | `stories.SendStoryRequest`, `EditStoryRequest`, `DeleteStoriesRequest`, `TogglePinnedRequest`, `(new)` albums |
| `react_story`, `reply_story`, `hide_stories`, `story_stealth` | `user, story_id, …` | C | `stories.SendReactionRequest`; `send_message(reply_to=InputReplyToStory)`; `stories.TogglePeerStoriesHiddenRequest`; `ActivateStealthModeRequest` |

### 3.8 Account (`account`) and Business (`business`)
| Tool | Args | Rule | Win |
|---|---|---|---|
| `my_profile`, `my_profile_photos`, `premium_limits` | – | A✓/A | `client.get_me()`+`GetFullUserRequest`; `photos.GetUserPhotosRequest`; `help.GetAppConfigRequest` |
| `update_profile` | `first_name?, last_name?, bio?` | C | `account.UpdateProfileRequest` |
| `set_username`, `usernames` | `username, chat?` | C / A | `account.UpdateUsernameRequest`/`channels.UpdateUsernameRequest`; `ToggleUsernameRequest`, `ReorderUsernamesRequest` |
| `set_emoji_status`, `name_color`, `personal_channel`, `profile_music`, `main_profile_tab` | … | C | `account.UpdateEmojiStatusRequest`, `account.UpdateColorRequest`/`channels.UpdateColorRequest`, `account.UpdatePersonalChannelRequest`, `(new)`, `(new)` |
| `stars_balance`, `stars_history`, `export_stars_history`, `stars_subscriptions` | – | A✓/A | `payments.GetStarsStatusRequest`, `GetStarsTransactionsRequest` (+CSV locally), `GetStarsSubscriptionsRequest` |
| `profile_gifts`, `arrange_profile_gift`, `gift_code_info`, `giveaway_status`, `collectible_info` | … | A/C | `payments.GetSavedStarGiftsRequest`, `SaveStarGiftRequest`/`ToggleStarGiftsPinnedToTopRequest`, `CheckGiftCodeRequest`, `GetGiveawayInfoRequest`, `fragment.GetCollectibleInfoRequest` |
| `active_sessions`, `web_sessions` | – | A | `account.GetAuthorizationsRequest` (read-only: ending sessions is left out on purpose), `GetWebAuthorizationsRequest` |
| `privacy_settings`, `set_privacy`, `privacy_exceptions` | `key, value, users?` | A / C FA! | `account.GetPrivacyRequest` / `SetPrivacyRequest(InputPrivacyKey*, rules)` |
| `account_checkup` | – | A | `account.GetPasswordRequest` (yes/no facts only: 2FA on, recovery email set; never the hint) |
| `quick_reaction` | `emoji?` | A/C | `messages.SetDefaultReactionRequest`; read from `help.GetConfig` |
| `switch_account` | – | A | L: choose another Telethon session (each account has its own executor) |
| `my_location`, `qr_code` | `link?` | A | L: WinRT `Geolocator`; `qrcode` library (no Telegram styling) |
| `business_settings` | – | A | `users.GetFullUserRequest(self)` → `business_work_hours/location/greeting/away/intro` |
| `set_business_hours`, `set_business_location`, `set_greeting_message`, `set_away_message`, `set_business_intro` | … | C | `account.UpdateBusinessWorkHoursRequest`, `UpdateBusinessLocationRequest`, `UpdateBusinessGreetingMessageRequest`, `UpdateBusinessAwayMessageRequest`, `UpdateBusinessIntroRequest` |
| `create_quick_reply`, `delete_quick_reply` | `shortcut, text` | C | `send_message` with `quick_reply_shortcut` / `messages.DeleteQuickReplyShortcutRequest` |
| `business_links`, `create_business_link`, `edit_business_link`, `delete_business_link` | `message, title` | A/C | `account.GetBusinessChatLinksRequest`, `Create…`, `Edit…`, `DeleteBusinessChatLinkRequest` |
| `disconnect_business_bot`, `chat_business_bot` | `chat?, pause\|remove` | C | `account.UpdateConnectedBotRequest(deleted=True)`, `ToggleConnectedBotPausedRequest`, `DisablePeerConnectedBotRequest` |
| `import_chat` | `path, chat` | C | `messages.CheckHistoryImportRequest`, `InitHistoryImportRequest`, `UploadImportedMediaRequest`, `StartHistoryImportRequest` |

### 3.9 App look, data and storage (`storage`), appearance tools
| Tool | Rule | Win |
|---|---|---|
| `chat_themes`, `set_chat_theme`, `wallpapers`, `set_chat_wallpaper` | A / C | `account.GetChatThemesRequest`, `messages.SetChatThemeRequest`, `account.GetWallPapersRequest`, `messages.SetChatWallPaperRequest` |
| `app_appearance`, `set_app_appearance` (A✓, 120 s), `create_app_theme` (A✓, 200 s), `remove_app_theme`, `app_icon` (A✓) | – | X: client UI. Partial: `account.CreateThemeRequest`/`UploadThemeRequest` for cloud themes; L: restyle our own UI or write a `.tdesktop-theme` the user opens |
| `app_language`, `set_app_language` | A / C | `langpack.GetLanguagesRequest`; L: our UI language |
| `app_settings`, `set_app_settings`, `search_settings`, `open_setting`, `app_version` | A/C | X: client settings. L: our own settings; `app_version` = our version |
| `storage_usage`, `clear_cache`, `set_keep_media`, `auto_download`, `set_auto_download`, `network_usage` | A/C | X: the app's cache. L: Telethon's cache folder + our download policy; network from our own counters |
| `open_in_app` | C | L: `tg://` URLs into Telegram Desktop (`os.startfile`); refuse login/passcode/proxy/payment screens |
| `screenshot` | A | L: capture the Telegram Desktop window (`PrintWindow` / Windows.Graphics.Capture) |

### 3.10 On-screen control (`screen`), mini apps (`miniapps`), chat widgets (`widgets`)
| Tool | Rule | Win |
|---|---|---|
| `ui_snapshot`, `ui_press`, `ui_action`, `ui_set_value`, `ui_scroll`, `ui_focus` | A✓ (snapshot) / C | X: they read the macOS accessibility outline of Telegram. L: Windows UI Automation (`pywinauto`/`uiautomation`) on Telegram Desktop; Qt's UIA tree is partial |
| `player_state`, `player_control` | A / A✓ | L: Telegram Desktop shows up in Windows System Media Transport Controls → `GlobalSystemMediaTransportControlsSessionManager` (WinRT) |
| `call_state`, `call_control` (A✓), `end_call`, `voice_chat_state`, `voice_chat_control` (A✓), `leave_voice_chat` | A/C | X for calls Telegram Desktop runs. Partial: `phone.LeaveGroupCallRequest`; or run calls ourselves with `py-tgcalls` |
| `mini_apps`, `mini_app_read`, `mini_app_click` (A✓), `mini_app_type`, `mini_app_scroll`, `mini_app_button` (A✓), `close_mini_app` (A✓), `mini_app_script` | A/C | Partial: `messages.RequestWebViewRequest`/`RequestAppWebViewRequest` gives the URL; drive it in WebView2 or Playwright and inject the `Telegram.WebApp` bridge ourselves. Telegram's own main/back buttons only exist in our host |
| `widgets_list`, `widget_read`, `widget_click` (A✓), `widget_keys` (A✓), `widget_script` (A✓) | A | X: Loom widgets in the macOS AI chat. L: render widgets as sandboxed HTML in our local chat UI (WebView2) with the same callbacks |
| `list_shortcuts`, `save_shortcut`, `pin_shortcut`, `delete_shortcut`, `shortcut_screen`, `run_shortcut` | A/C | L: assistant shortcuts are features of the AI chat UI; rebuild them in our UI (`/v1/shortcut` and `/v1/write` already produce and run the scripts) |

### 3.11 Interface add-ons and screen edits (`addons`): impossible outside Telegram for macOS
| Tool | Rule (verified) | Win |
|---|---|---|
| `addon_capabilities`, `addon_list`, `addon_read`, `addon_history`, `addon_inspect` | A✓ | X |
| `addon_new`, `addon_write`, `addon_check`, `addon_test`, `addon_preview` | A✓ (blocked in Lockdown) | X |
| `addon_apply` (`required: [id, summary]`), `addon_rollback`, `addon_set_enabled`, `addon_remove`, `addon_request_permission` | C✓, timeout ≥175 s, consent always | X |
| `addon_edit_installed` | consent | X |
| `loom_docs`, `loom_strings`, `loom_list_screens`, `loom_read_screen`, `loom_check`, `loom_render`, `loom_version`, `loom_pending_changes`, `loom_read_components` | A | X |
| `loom_write_screen`, `loom_edit_screen` (`id, edits:[{old,new}], request, dry_run?, apply?`), `loom_revert_screen` | C✓ | X |

Substitutes: (a) **automations and watchers** become Telethon event handlers (`events.NewMessage`, `events.MessageEdited`,
`events.ChatAction`, `UserUpdate`) in the executor, driven by the existing `/v1/hooks/event` contract; (b) **panels, widgets, badges**
become panes in our own Windows app (WebView2), fed by the same Telegram read tools; (c) **restyling** becomes a generated Telegram Desktop
theme (`.tdesktop-theme`) the user applies. Telegram Desktop has no plugin API, so nothing runs inside it.

### 3.12 Hard-coded rules (enforced by Telegram's dispatcher, not by the harness)

- The policy file `telegram-permissions.json` (sealed by `StateSeal` in the Keychain): `{version:2, enabled, fullAccess, actions:{name:
  "allow"|"confirm"|"deny"}, blockedChats:["id"|"@user"], maxMessages:30}` (1–100). `fullAccess` loads only with `version ≥ 2`.
  CLI and chat: `permissions set <action> allow|confirm|deny`, `full-access on|off`, `block|unblock <chat>`, `enable|disable`,
  `max-messages N`, `reset`. Order `deny < confirm < allow`: loosening asks on the Mac, tightening never asks.
- The policy goes with **every** action (`permissions` in `/v1/actions/next`), so the executor always applies the latest copy.
- **Always refused**: secret chats; Telegram service notifications `777000`; chats in `blockedChats`.
- **Full Access** (`fullAccessSummary`): what the user asks for runs without asking, sending included (replies, silent, scheduled,
  files, forwards). Still asks: deleting, editing, blocking, leaving chats, privacy and admin changes, starting a live location share,
  and anything a hook or an automation writes (`_hook:true`).
- Plan mode: changing actions are refused during that turn. Lockdown: only `allow` reads (`LockdownPolicy`). Evaluation chats: only
  `EvalChats.readActions`. A tainted session (it read others' text) sends `_tainted` and `_said`, and Telegram shows what the user
  actually asked.
- **Left out on purpose** (`telegram-coverage.py`): login, passwords, 2FA settings, passcode, email/phone changes, ending sessions,
  proxies, Passport, secret chats, payments, gifts/giveaways that spend Stars, service notifications, the TON wallet, gift crafting,
  broadcast-group conversion, connecting a Business chatbot. `open_in_app` refuses links to those screens.
- Background (non-front) accounts refuse the on-screen actions (`LocalAgentActionDispatcher.foregroundActions`) with a hint to call
  `switch_account` first.

---

## 4. Chat commands (`POST /v1/command`, `ClientServer.commands`)

No model is involved; anything that loosens security still asks on the Mac. `/harness` or `/commands` print the help.

| Command | Effect (handler → tool) |
|---|---|
| `/status` | agent ready?, model, provider, key, VM internet |
| `/model [id] [effort]`, `/models [filter]` | show or switch (`hooks.setModel`); list ≤40 |
| `/plugins`, `/install <plugin>`, `/plugin <.md text>`, `/uninstall <plugin>` | `plugins/remove_plugin` and friends |
| `/tasks`, `/stop <id>` | background tasks (last 20), stop one |
| `/automations`, `/pause <id>`, `/resume <id>`, `/cancel <id>` | scheduled tasks and watches |
| `/agents`, `/agents remove <agent>`, `/ask <agent> <message>` | `tasks/remove_agent`, `tasks/ask_agent` |
| `/memory`, `/memory review`, `/memory clear confirm`, `/remember <fact>`, `/forget <id>`, `/recall <question>` | `UserMemory` (+ `memory/review_memory`) |
| `/mcp`, `/mcp add <preset\|id> [cmd]`, `/mcp remove\|on\|off <id>`, `/mcp tools <id>`, `/mcp rule <id> <tool> allow\|confirm\|deny` | `harness/add_mac_server`, … |
| `/vm`, `/vm cpus <n> memory <GB> internet on\|off` | `hooks.changeVM` |
| `/permissions`, `/permissions <action> allow\|confirm\|deny`, `/permissions full on\|off`, `/block <chat>`, `/unblock <chat>` | `harness/telegram_permissions`, `set_telegram_permission`, `set_full_access`, `block_chat` |
| `/scripts`, `/scripts <script> allow\|confirm\|deny` | Mac scripts |
| `/secrets`, `/secrets add <NAME> [reason]`, `/secrets remove <NAME>` | `secrets/request_secret` (the value is typed on the Mac) |
| `/approvals ask\|auto` | `harness/set_auto_approve` |
| `/login chatgpt [model]`, `/logout chatgpt` | ChatGPT plan sign-in |
| `/restart`, `/limit <n\|unlimited>`, `/log [lines] [filter]` | restart the agent, `set_daily_limit`, `recent_log` |
| `/hooks`, `/hooks pause\|resume\|remove <id>` | app hooks |
| `/tools`, `/tools learned [on\|off\|reset]`, `/tool <service>/<tool> {json}` | list tools, tool learning, run any harness tool |
| `/loop [interval] <prompt>`, `/loop list`, `/loop stop <id>\|all` | repeat a prompt in this chat |
| `/plan <task>` (in `/v1/message`) | read-only planning turn, answer in a ```plan block |
| `/goal <condition> [turns=N] [time=90m]`, `/goal`, `/goal clear\|resume` | keep working until met (25 turns / 3 h by default) |
| `/new`, `/reset` (Telegram side) | `POST /v1/reset` |
| `/compact` (Telegram side, or about 80 messages) | `POST /v1/compact` |
| plugin commands (front matter `commands:`) | expand to a prompt for the model |

---

## 5. Windows mapping

### 5.1 Architecture

- **Executor = Telethon user client.** It replaces `LocalAgentActionService`: it long-polls `GET /v1/actions/next?wait=25&features=…`,
  validates the arguments, applies the policy (rules, Full Access exceptions, 777000, secret chats, `blockedChats`, `_hook`, plan
  turns), asks the user when the rule is `confirm`, runs the action on the session for `_account`, and posts `/v1/actions/result`.
  At start it reports what it really implements with `POST /v1/telegram-tools`; the broker then refuses the rest with a clear message,
  so a partial port degrades cleanly. Keep the 40 s connection grace (poll at least every 25 s).
- **Front ends.** (1) A local chat window (WinUI/WebView2 or Electron) that speaks `/v1/message` NDJSON, `/v1/turns/attach`,
  `/v1/command`, `/v1/cancel`, `/v1/reset`, `/v1/compact`, renders `assistant_message` events, shows confirmation cards, and hosts
  HTML widgets. (2) The existing Bot API remote-control bot (`TelegramBot/`, chat `-268268`) is already platform-neutral and gets the
  same stream and `/v1/confirm` buttons.
- **Event delivery.** In the macOS app, `assistant_message`, `task_progress`, `goal_progress` and `harness_approve` reach Telegram
  through the action queue. On Windows, the local UI should poll the same queue or a dedicated `GET /v1/events/next` that uses the same
  broker. Do not deliver them through Telethon as real messages to Saved Messages, since that would leak assistant output into the
  account.
- **Accounts.** Use one Telethon `TelegramClient` per account, keyed by user id, so `Automations.account(chat)` keeps working. The
  assistant chat id stays `<accountUserId>-<conversation>`.
- **Chat resolution.** Accept `me`, `@username`, numeric id (bot-API style `-100…` for channels), `t.me` links, then exact or fuzzy
  dialog title. On an ambiguous title, return an error that lists the candidates, because the SOUL tells the model to ask when unsure.
- **Results.** Keep the same JSON shapes (section 3 header), ISO dates and short error texts for the model. Map `FloodWaitError` to
  "Telegram asks to wait N s; try later". Avoid bulk writes: user-account automation can get the account limited.
- **Confirm UX.** Return `{awaiting_approval:true}` after about 170 s and keep the card for 12 h. On an answer, run exactly what the
  card showed and tell the agent with a `[Approval update: …]` turn (`POST /v1/message` with `own` empty). For send previews, use
  `messages.SaveDraftRequest` with `awaiting_user` semantics.

### 5.2 Impossible without Telegram for macOS (and substitutes)

| Area | Tools | Substitute |
|---|---|---|
| Loom add-ons and screen edits | all `addon_*`, `loom_*` (29) | local panes and automations in our app; Telethon event handlers; `.tdesktop-theme` |
| AI-chat widgets and shortcuts | `widget*`, `widgets_list`, `*shortcut*` | HTML widgets and shortcuts in our chat UI |
| On-screen UI | `ui_*`, `current_screen`, `open_*`, `show_*`, `select_messages`, `open_setting`, `search_settings`, `open_qr_studio` | `tg://` deep links into Telegram Desktop + UI Automation, or show it in our UI |
| App-local settings and cache | `app_*`, `set_app_*`, `create_app_theme`, `remove_app_theme`, `app_icon`, `storage_usage`, `clear_cache`, `set_keep_media`, `auto_download`, `set_auto_download`, `network_usage`, `downloads`, `download_control`, `start_download`, `reveal_download`, `recent_searches`, `clear_recent_searches`, `do_not_translate`, `saved_messages_view` | apply to the Telethon client and our app instead; say "Telegram Desktop setting, change it there" |
| Live media | `call`, `call_state`, `call_control`, `end_call`, `voice_chat_state`, `voice_chat_control`, `join_voice_chat`, `leave_voice_chat`, `player_*` | SMTC for the player; `py-tgcalls` for group calls; deep link for private calls |
| Native sheets | `open_invoice_checkout`, the mini-app main/back buttons | open the link in Telegram Desktop; WebView2 host for mini apps |
| Mac-only | `my_location` (WinRT Geolocator works), `recognize_text` (WinRT OCR works), `screenshot` (Windows capture works), `qr_code` (unstyled) | as listed |
| Unknown or new TL | `news_*`, `search_posts`, `communities`, `member_tag`, `contact_note`, `poll_option`, checklists, `profile_music`, `main_profile_tab`, `story_albums`, `suggest_birthday`, `channel_direct_messages`, `suggested_posts`, `summarize_message`, `my_bots` | check the Telethon layer (or patch the TL schema); otherwise report them as unavailable via `/v1/telegram-tools` |

By my count from the tables above (an estimate), about 230 of the 343 tools map directly to Telethon or raw MTProto calls,
about 60 need a local substitute, and about 50 (add-ons, Loom, AI-chat widgets and shortcuts, live call control) have no real equivalent.

### 5.3 Local transport and authentication on Windows

- **Recommended: a named pipe `\\.\pipe\dictator-agent-<user SID hash>` carrying the same HTTP/1.1 + NDJSON framing.**
  Create it with a DACL that allows only the current user's SID (plus SYSTEM), `PIPE_REJECT_REMOTE_CLIENTS`, and
  `FILE_FLAG_FIRST_PIPE_INSTANCE` so nobody can squat the name. For each connection, call `GetNamedPipeClientProcessId` →
  `QueryFullProcessImageNameW` → `WinVerifyTrust` + certificate subject/thumbprint pinning. That is the Windows equivalent of
  `LOCAL_PEERTOKEN` + `SecCodeCheckValidity`, and it keeps the three scopes: `full` for our signed UI and executor, `setup` for the
  setup CLI, `none` (only `GET /v1/status`) for everyone else. The client checks the server the same way with
  `GetNamedPipeServerProcessId`. Use `ImpersonateNamedPipeClient` only to double-check the SID. (AF_UNIX exists on Windows 10 1803+,
  but its peer-identity support is weaker; named pipes are the native choice.)
- **Alternative for browser or Electron front ends: loopback HTTP** on `127.0.0.1:<random port>`. Write the port and a 256-bit bearer token
  to `%LOCALAPPDATA%\Dictator\client.json`, DPAPI-protected (`CryptProtectData`, current-user scope) with an owner-only ACL. Require
  `Authorization: Bearer`, reject requests with a `Host` other than `127.0.0.1:<port>` (DNS rebinding) and any `Origin` header (CSRF),
  and rotate the token every start. Scopes are separate tokens (full and setup). `GET /v1/status` may stay tokenless.
- **Pairing** stays a two-step consent: Dictator sets `pairingRequested`, the user approves in the client, the client sends
  `POST /v1/pair {accept:true}`. Seal "paired", the permission files and Lockdown with an HMAC key in DPAPI or Windows Credential
  Manager (the `StateSeal` equivalent), so editing a file can't loosen them.
- **Telethon login** (`api_id`/`api_hash` from my.telegram.org, phone code, 2FA password) is typed **by the user** in the executor's
  own window and never goes through the agent. Encrypt the `.session` file with DPAPI (StringSession stored through `CryptProtectData`).
- **VM side**: `/harness/*` (proxy) and the Hermes API (`/v1/chat/completions` with `X-Hermes-Session-*`) are unchanged. Only the
  hop (vsock → Hyper-V socket or WSL2 localhost) differs, which is out of scope here.
