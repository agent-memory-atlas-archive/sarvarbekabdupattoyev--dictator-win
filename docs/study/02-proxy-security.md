# 02 — Host model proxy, providers, security layer

Source: `D:\Dev\harness\upstream-dictator\Sources\HarnessCore` (Swift, macOS). Read-only study for a Windows
(Python host) re-implementation. All constants below are quoted from the code; "GAP" marks something the code does
not settle or that does not port directly.

Topology in one line: the Linux VM (Hermes agent) talks HTTP/1.1 to the host over **vsock port 8080**
(`GuestScripts.proxyPort`); the host's `ProxyServer` serves `/harness/*` (tools, files, logs, guard hooks) and
`/llm/*` (model calls). Only `/llm/*` forwards leave the Mac. Telegram talks to the host over a different channel
(`agent.sock`, `ClientServer`, mode 0600, code-signature peer checks), covered here only where security touches it.

---

## 1. The proxy (`ProxyServer.swift`, `HTTP.swift`, `LLMPolicy.swift`, `UpstreamFetcher.swift`)

### 1.1 Transport and limits

| Item | Value |
|---|---|
| Listener | `VZVirtioSocketListener` on vsock 8080; each connection fd is `dup`ed and served on a concurrent queue `agent-harness.proxy` |
| "privileged" connection | guest **source port <= 1023** (`GuestGuardian.reservedPortLimit = 1023`), i.e. only root in the VM can bind it |
| Socket timeouts | `SO_RCVTIMEO` `requestWait = 60` s, `SO_SNDTIMEO` `replyWait = 60` s |
| Request parser | `maxHeaderBytes = 64 KiB`, `maxBodyBytes = 64 MiB`, chunked + content-length; chunk line limit 1024, trailer 8192 |
| Concurrency gate | heavy `/harness/*` calls max `maxHarnessCalls = 32` → `503 {"ok":false,"error":"Dictator is busy with 32 other tool calls; try again in a moment"}`. "Light" (not counted) = non-POST except `GET /harness/widgets/next`, plus `POST /harness/log` |
| Unknown top-level path | `404 {"error":"unknown route"}` (journal `[proxy] blocked unknown route`) |
| Bad HTTP | `400 {"error":"bad request"}` |
| In-process callers | `quickCompletion()` builds a `socketpair(AF_UNIX)` and writes a raw `POST /llm/v1/chat/completions` to itself (so host-side jobs go through the same policy, daily limit and journal). Payload: `{model, stream, max_tokens:60, reasoning_effort:"low", messages:[system,user], prompt_cache_key?}`, timeout 25 s |

The VM's Hermes is configured (`GuestScripts.swift:383+`) with `model.base_url = http://127.0.0.1:8080/llm/v1` and
`model.api_key = "vm-placeholder"` (`GuestGuardian.placeholderSecret`); same for `auxiliary.vision` and
`auxiliary.compression`, and per-lane `platforms.api_server.extra.model_routes.harness-fast|harness-deep.base_url`.
The real key never enters the VM.

### 1.2 `/harness/*` routes (caller = VM unless noted)

All bodies JSON unless noted. Tool replies are always HTTP 200 with `{"ok":true,"result":...}` or
`{"ok":false,"error":"..."}`.

| Method + path | Caller | Request → Response |
|---|---|---|
| `GET /harness/bootstrap.sh` | VM boot | `text/x-shellscript` from `GuestScripts.bootstrap(config, agentAPIKey)` |
| `POST /harness/log` | VM services | newline-separated text; each line → `onGuestEvent` and journal `[guest]` (lines starting `hermes: ` become `agent: `; tar noise and box-drawing lines dropped). `204` |
| `GET /harness/uploads/<id>` | VM (Telegram attachments) | `{"ok":true,"result":upload.json}` or 404; marks the calling session "outside" in the guard |
| `GET /harness/models/status` | VM | `text/plain` memory-model state (starts the model store if idle) |
| `GET /harness/models/files/<name>` | VM | `application/octet-stream`, streamed in 1 MiB chunks |
| `GET /harness/files/<name>` | VM boot | `text/plain` from `GuestFiles.file(named:)` (`harness_mcp.py`, `SOUL.md`, guides; no secrets) |
| `GET /harness/tools/<service>` | `harness_mcp.py` | tool catalog JSON; under Lockdown `LockdownPolicy.json(service)` (filtered); Telegram list filtered by tools the app offers |
| `GET /harness/maintenance.sh` | VM | script or 404 |
| `GET /harness/secrets.env` | VM boot | `text/plain` lines `export NAME='value'` (single quotes escaped `'\''`); **empty under Lockdown**; `TGCLOUD_TOKEN` never exported (`SecretVault.macOnly`). Guest writes it to `/home/hermes/.harness/secrets.env` |
| `GET /harness/widgets/next?wait=N` | VM widget runner | long-poll (`wait` clamped 0..55, default 25) → job JSON or `204` |
| `POST /harness/widgets/result` | VM widget runner | `{"id","ok","result"|"error"}` → `{"ok":true}` 200/404 |
| `GET /harness/widgets/names` | VM | text, one name per line |
| `GET /harness/widgets/bundle/<name>` | VM | `application/gzip` |
| `POST /harness/egress` | **root only** (egress relay) | `{"host","port"?,"dns"?,"process"?:{window,known,label,live,fetch}}` → `{"allow":bool}`; Telegram Serverless hosts always `false`; else `InjectionGuard.egress(...)` (may block on a user prompt) |
| `GET /harness/guardian/next?wait=N` | **root only** | job long-poll for the in-VM guardian |
| `POST /harness/guardian/result` | **root only** | `{"id","ok","result"|"error"}` |
| `POST /harness/guardian/claim` | **root only** | listed in `rootOnly` but has no handler (falls to the generic route → 404) |
| `POST /harness/builtin` | VM `harness-guard` plugin (before each Hermes built-in tool) | `{"tool","args","session_id","conversation_id","tool_call_id"}` → `{"allow":true}` or `{"allow":false,"message":...}` |
| `GET /harness/ping` | anyone | `pong\n` |
| `<any> /harness/tgcloud/...` | VM `tgapp deploy` | Telegram Serverless deploy proxy to `https://cloud.telegram.org`; refused in Lockdown; passes a "tainted" flag |
| `POST /harness/<service>/<tool>` | `harness_mcp.py` (MCP tools `mcp__<service>__<tool>`) | tool arguments JSON → `ToolRouter.call` (Lockdown → guard → handler → fence). Journal `[tools] service/tool ← ok|error: …` (not for telegram) |

`rootOnly = {/harness/egress, /harness/guardian/next, /harness/guardian/result, /harness/guardian/claim}`: an
unprivileged connection gets `403 {"error":"only Dictator's root services may call this"}`.

Host-only argument names that the VM may not set (stripped from every tool call, then re-added by the host):
`_tainted`, `_said`, `_source`, `_host`, plus the redirect-gate parameter (`ToolRouter.hostOnlyParameters`).

### 1.3 `/llm/*` routes and policy (`LLMPolicy.decide`)

- If the host has no model key in this mode: `403 {"error":{"message":"the harness has no model key in this mode","type":"harness_policy"}}`.
- Path must start `/llm/v1/`, else `404 "unknown llm route"`.
- `upstreamPath` must equal or start with (`p + "/"`) one of
  `allowedPaths = ["chat/completions","embeddings","models","generation","key"]`, must not contain `..`, and for
  provider `chatgpt` only `chat/completions` and `models`. Otherwise
  `403 "llm endpoint <x> is not allowed by the harness"`. (docs/architecture.md omits `embeddings`; code allows it.)
- Anything that is not `POST chat/completions` is forwarded **unchanged** (query string kept), body redacted if not GET.
- Errors use `{"error":{"message":...,"type":"harness_policy"}}`.

**Rewrite of `POST chat/completions` (in this order):**
1. **Lanes / fast lane.** `model` = `harness-fast` or `harness-deep` (`AgentLane.routePrefix = "harness-"`) is replaced
   by the lane route: fast → `config.fastModel` (or `config.model` if empty) with effort `"low"`; deep →
   `config.model` with effort `"high"`. Host picks the lane with `AgentLane.auto(text)`: single-line text,
   `<= 60` chars (`quickLength`) → fast, when `autoSpeed` is on (custom agents can pin a lane).
2. **Allowed models.** If not a lane and `model ∉ allowedModels ∪ {defaultModel} ∪ laneModels` → `model = defaultModel`,
   journal `model X is not allowed, using Y` (only if X != config.model). `updateModel()` resets `allowedModels` to `[]`.
3. **max_tokens cap.** `max_tokens`/`max_completion_tokens` > `maxTokens` (default **16384**) are clamped; if neither is
   present `max_tokens = maxTokens`. For provider `openai`/`custom` and model basename starting `gpt-5|gpt-6|o1|o3|o4`,
   `max_tokens` is moved to `max_completion_tokens`.
4. **Reasoning normalisation** (`efforts` = per-model levels, see 2.5; `lowest = efforts.ids.first ?? "low"`;
   `sent = reasoning.effort ?? reasoning_effort ?? "none"`; "disables" = `reasoning.enabled==false`, or
   `exclude==true` with no effort, or effort `none|minimal`, or `reasoning.max_tokens==0`, or
   `reasoning_effort ∈ {none,minimal}`):
   - openrouter: if disables and (levels unknown/empty or `sent` unsupported) → delete `reasoning_effort`,
     `reasoning = {"effort": lowest}`.
   - chatgpt: if disables → delete `reasoning`, `reasoning_effort = unsupported ? lowest : sent`.
   - `applyEffort(lane.effort ?? config.effort)`: if levels known-empty and provider `openai|xai` → drop
     `reasoning_effort`; if a sent `reasoning_effort` is not a supported id → nearest supported (ties → lower).
     Then per provider: openrouter `reasoning:{effort}`; openai/xai/chatgpt `reasoning_effort`; anthropic: if
     levels known and not `thinkingBudget` → `output_config:{effort}`; else `low` → delete `thinking`; else
     `budget = min(medium ? 4000 : 12000, maxTokens - 1024)`, if `>= 1024` →
     `thinking:{type:"enabled",budget_tokens:budget}` and delete `temperature`.
   - openrouter: move any `reasoning_effort` into `reasoning.effort`, always delete `reasoning_effort`.
5. **Projection** (`LLMRequestJSON.project`): pops `dictator_fold_batches` (`[[start,count,stub],…]`, stub ≤ 512 B)
   and replaces each valid assistant-tool-call batch (before the last assistant message, ids/outputs match) with
   one `{"role":"assistant","content":stub}`. If no `tool_search`/`mcp__harness__expand_history` tool exists,
   identical tool outputs > 2048 B before the last assistant message are replaced with
   `"[Identical full tool output above at call_id <id>.]"` (ids `[A-Za-z0-9_-]{1,128}`).
6. **Stable encoding** (`LLMRequestJSON.encode`): key order `tools`, `instructions`, other settings sorted,
   history key (`messages`/`input`) last; sorted keys, unescaped slashes. Purpose: prompt-cache prefix stability.
   Re-implement with `json.dumps(sort_keys=True, separators=(",",":"), ensure_ascii=False)` and the same top-level order.

`request_context.py` (guest middleware `harness-context`, `llm_request` hook) produces those folds: turn budget
`TURN_BUDGET = 96 KiB`; folded spans become `"[<label>. Call mcp__harness__expand_history(ref=\"<sha256[:20]>\") alone to restore.]"`;
it also shortens the `tool_search` description and strips skill descriptions from the `## Skills` index. It passes
batches to the host via `extra_body.dictator_fold_batches`.

### 1.4 Budget gates (completions only)

- **Deep-memory budget:** body contains `"harness-fast"`, `model == "harness-fast"` and no `tools` →
  `RateWindow(limit: 240, window: 3600)`; over → `429 {"error":{"message":"deep memory's hourly model budget is used up; try again later","type":"rate_limit_exceeded"}}`.
- **Daily limit** (`UsageCounter`): file `usage.json` = `{"day":"YYYY-MM-DD","count":N}` (local time zone, reset at
  local midnight, atomic write each request). `limit 0 = unlimited` (default); valid values 0 or 10…100000. Over →
  `429 "Dictator daily limit of N AI requests is used up. Raise it in Dictator → Model, or it resets at midnight."`.
- Then `onCompletionRequest(redacted body)` (feeds tool learning/recipes) and `onToolResults(ToolIO.latest(...))`.
- Journal: `[llm] request #N today → chat/completions (B bytes) from <X-Harness-Client> after <previous tool calls>`.

### 1.5 Forwarding (generic providers)

- URL = `config.llmBaseURL` (trailing `/` trimmed) + `/` + upstreamPath (+ original query).
- Headers copied from the VM: **only** `Content-Type`, `Accept`, `User-Agent`. Everything else (incl. the
  placeholder `Authorization`) is dropped; provider headers are added (2.2).
- Body: `SecretVault.redact(body)` — every vault value of length >= 6 (`minimumRedactedLength`), plus its two
  JSON-escaped forms, replaced with `[secret NAME]` (longest first). Journal `[secrets] removed secret values from a model request`.
- If provider is local/private-address (`LocalModelMonitor.watches`: not sign-in and `isLocal` or private IP) and the
  last health check says `notRunning`/`otherAddress` → `503 {"ok":false,"error":{"message","type":"local_model_unavailable","code":kind}}` without calling.
- Provider `openai`/`custom*` with model basename starting `gpt-6` → `forwardAsResponses` (chat → Responses API,
  `POST <base>/responses`, `Accept: text/event-stream`, translated back; see 2.6).
- `UpstreamFetcher` modes: `.stream` (status + upstream headers + raw bytes passed through, chunked to the VM),
  `.buffered(transform)`, `.translate(ResponsesStreamTranslator)`. Request timeout 600 s, resource 3600 s, ephemeral
  session, no cookies/cache, 4 conns/host, pool of 4 URLSessions. Idle timeout for completions `apiIdleTimeout = 300` s.
  Hang-up check every <= 2 s (`writer.peerClosed`) cancels the upstream task.
- Transport failure with no status → `502 {"ok":false,"error":{"message":"upstream request failed: …"}}`; for a
  stream already in SSE, a final `data: {"error":{"message":"the model's reply was cut off: …","type":"upstream_disconnected"}}`.
- Logs the first 300 bytes of any error body (redacted); on 400 logs all non-`messages`/`tools` fields; on 401 logs
  `store the right one with: agent-harness secret set llm`.

### 1.6 ChatGPT plan forwarding (`forwardToChatGPT`)

- Token from `ChatGPTAccount.accessToken()` (refresh if < 300 s left); failure → `503` (retryable) or `401`
  `{"error":{"message","type":"chatgpt"}}`.
- Base `ChatGPTAccount.resource = "https://api.openai.com/v1"` (DEBUG override `AGENT_HARNESS_CHATGPT_BASE`, 127.0.0.1 only).
- `models`: served from `ChatGPTModelList` cache (fresh 10 min, usable 24 h, background refresh) as OpenAI list
  JSON; other paths → `404 "ChatGPT plan sign-in supports chat and models only"`.
- Completion: `ResponsesBridge.request(fromChat:, options: responseOptions)` → `POST /responses` with
  `Authorization: Bearer`, `Content-Type: application/json`, `Accept: text/event-stream`, `session_id` and
  `conversation_id` = `prompt_cache_key`, and `x-codex-turn-state` (sticky routing: value captured from the response
  header, kept per conversation 900 s, <= 4096 chars, <= 200 entries, cleared when a new user turn starts = last
  messages are not tool results of the last assistant call).
- Order: WebSocket first (if enabled, `chatGPTWebSocket` config, not paused) → HTTP SSE fallback.
- HTTP timeouts: first byte `45` s, idle `240` s, `chatGPTAttempts = 3` on stall, then
  `504 {"error":{"message":"ChatGPT is not answering right now. Try again in a minute.","type":"chatgpt","code":"timeout"}}`
  with `x-should-retry: false`. A conversation that just gave up answers repeats within `3` s with the same 504.
- `service_tier` is dropped for the rest of the process on `429` or `400/403` whose body mentions
  `service_tier|priority|unsupported`.
- `LoopCuts`: if the translator cut a loop, the request fingerprint (`sha256(sorted messages)[:12]`) is remembered
  120 s; the identical retry runs with the loop guard off.

---

## 2. Providers

### 2.1 Catalog (`LLMProviders.all`)

| id | title | baseURL | default model | preferred (pick order) | key page | flags |
|---|---|---|---|---|---|---|
| `openrouter` | OpenRouter | `https://openrouter.ai/api/v1` | `anthropic/claude-sonnet-5.5` | sonnet-5.5, opus-5.5, `openai/gpt-5`, `anthropic/claude-sonnet` | openrouter.ai/keys | |
| `anthropic` | Claude (Anthropic) | `https://api.anthropic.com/v1` | `claude-sonnet-5-5` | sonnet-5-5, opus-5-5, claude-sonnet, claude-opus | console.anthropic.com/settings/keys | (OpenAI-compatible `/chat/completions`) |
| `openai` | OpenAI API key | `https://api.openai.com/v1` | `gpt-5` | gpt-5.5, gpt-5.1, gpt-5, gpt-4.1, gpt-4o | platform.openai.com/api-keys | |
| `chatgpt` | ChatGPT plan sign-in | `https://api.openai.com/v1` | `""` | gpt-6.1-sol, gpt-6.1, gpt-6, gpt-5.5, gpt-5 | chatgpt.com/#settings/Usage | `signIn` |
| `xai` | Grok (xAI) | `https://api.x.ai/v1` | `grok-4` | grok-4, grok-4-fast, grok-3 | console.x.ai | |
| `ollama-cloud` | Ollama Cloud | `https://ollama.com/v1` | `glm-5.3` | glm-5.3, kimi-k3, deepseek-v4.1-flash, gpt-oss:120b | ollama.com/settings/keys | `publicModelList` (key validated by a 16-token probe; 200/402/429 = valid) |
| `ollama` | Ollama (local) | `http://127.0.0.1:11434/v1` | `""` | qwen3, gpt-oss, llama3.3, gemma3, mistral, llama3 | ollama.com/download | `isLocal` |
| `lmstudio` | LM Studio (local) | `http://127.0.0.1:1234/v1` | `""` | qwen3, openai/gpt-oss, gpt-oss, llama-3.3, gemma-3, mistral | lmstudio.ai | `isLocal`; alternates ports 1234/1235 |
| `custom` / `custom-*` | Custom OpenAI-compatible | user | user | — | — | `isCustom` |
| `omniroute` | OmniRoute AI gateway | `http://127.0.0.1:20128/v1` | — | — | github.com/diegosouzapw/OmniRoute | `isCustom` |

`pickModel(available)`: default if listed → first preferred listed → newest (`sorted(>)`) id with a preferred
prefix → sign-in: first listed → local: first sorted non-`embed` id → default. Config default:
`model "anthropic/claude-sonnet-5.5"`, `llmBaseURL openrouter`, `maxTokens 16384`, `dailyRequestLimit 0`.
Config option sets: `efforts ["", none, minimal, low, medium, high, xhigh, max]`, `verbosities ["", low, medium, high]`,
`serviceTiers ["", auto, default, flex, priority]`; verbosity/serviceTier only apply to `chatgpt`
(`responseOptions = {verbosity?, service_tier?}`).

Custom address rules (`customAddress`): strip trailing `/chat/completions|/completions|/models` and `/`; no query;
`https` anywhere, `http` only for private addresses (127.0.0.1, localhost, ::1, `*.local`, 10/8, 192.168/16,
172.16/12, 127/8). Key guessing: `sk-or-`→openrouter, `sk-ant-`→anthropic, `xai-`→xai, `sk-`→openai.
Key shape check: 8…512 chars, no whitespace.

### 2.2 Auth headers (`LLMProvider.headers(key:)`)

- Default: `Authorization: Bearer <key>`.
- anthropic: + `x-api-key: <key>`, `anthropic-version: 2023-06-01`.
- openrouter: + `HTTP-Referer: https://telegram.org`, `X-Title: Telegram Dictator`.
- custom with empty key or key `"local"` (`LLMProvider.localKey`): **no** headers. Local providers use key `"local"`.
- ChatGPT: `Authorization: Bearer <OAuth access token>` (+ headers in 1.6/2.7).

Validation (`LLMKeyValidator`): `GET <base>/models` (15 s); 401/403 → rejected. Custom: models list, else a
`POST /chat/completions` probe `{"model","messages":[{"role":"user","content":"Hi"}],"max_tokens"|"max_completion_tokens":16}` (30 s).

### 2.3 Model key storage

Keychain account `llm-<providerId>` (`Harness.keyAccount`). Legacy single account `llm` is migrated on first read
when the key prefix matches (or no prefix guess and it is the configured provider). Custom endpoints:
`CustomLLMEndpoint {id,name,baseURL,model,hasKey}` in `config.json` `customProviders`, key in `llm-<endpointId>`.

### 2.4 Local model health (`LocalModelHealth.swift`)

Kinds: `ok, notRunning, noModel, modelMissing, otherAddress, badAddress`. Monitor constants: `maxAge 15` s,
`timeout 2` s, `verdictAge 600` s, `completionTimeout 20` s. Probes `GET /models`; detects Open WebUI pages
(suggests `<base>/api`), LM Studio on the other port, "no model loaded" text. JSON exposed:
`{"reachable","kind","provider","problem"?,"suggestedBaseURL"?,"gateway"?}`.

### 2.5 Reasoning levels (`ModelEfforts.swift`)

Order `none < minimal < low < medium < high < xhigh < max`. Sources: API listing parse (ChatGPT
`models[].supported_reasoning_levels[].effort` + `default_reasoning_level`; generic `data[].reasoning.supported_efforts`;
OpenRouter models without it → unsupported; Anthropic `capabilities.effort.<level>.supported` /
`capabilities.thinking.types.enabled.supported`) else static table:
- anthropic: fable-5, mythos-5, opus-5, opus-4-8, opus-4-7, sonnet-5, haiku-5 → low…max (default `medium` for
  opus-5-5/haiku-5-5, else `high`); opus-4-6/sonnet-4-6 → low,medium,high,max with thinking budget; opus-4-5 → low,medium,high budget.
- openai: `o1|o3|o4` → low/medium/high (medium); gpt-5, -mini, -nano → minimal…high (medium); gpt-5.1 → none,low,medium,high (none); gpt-4* unsupported.
- xai: grok-3-mini → low/high; others unsupported. Local/custom/omniroute: unsupported.
Store refresh: 600 s, or 6 h if the model is already known. `resolve()` = nearest supported by index distance, ties
to the lower level; unknown request → model default.

### 2.6 Responses bridge (`ResponsesBridge.request(fromChat:)`)

Chat → Responses mapping:
- First `system` message (before any input) → `instructions`; later system → `{"type":"message","role":"system","content":[{"type":"input_text"}]}`.
- `assistant` text → `output_text` message; each `tool_calls[i]` → `{"type":"function_call","call_id","name","namespace":"harness","arguments"}`.
- `tool`/`function` → `{"type":"function_call_output","call_id","output"}`.
- user/developer content parts: `text` → `input_text`; `image_url` → `input_image{image_url}`; `file{file_data,filename}` → `input_file`.
- Fixed: `"store": false`, `"stream": true`, `model`.
- `prompt_cache_key` = chat's, else `"harness-" + sha256(model + instructions)[:12 bytes hex]`.
- tools → `[{"type":"namespace","name":"harness","description":"Tools of this agent.","tools":[{type:"function",name,parameters,description?,strict?} sorted by name]}]`;
  `tool_choice` string kept / `{"type":"function","name"}`; `parallel_tool_calls` kept.
- `reasoning_effort` or `reasoning.effort` → `reasoning:{effort}`.
- `response_format` json_schema/json_object → `text.format`; options `verbosity` → `text.verbosity`, `service_tier`.

Stream translator (Responses SSE/WS events → chat.completion.chunk SSE or one chat.completion JSON):
`response.created|in_progress` → id; `response.output_text.delta` → content delta; `response.output_item.added`
(function_call) → tool_call header; `response.function_call_arguments.delta` → argument delta;
`response.output_item.done` → completes missing args; `response.completed|incomplete` → usage
(`prompt_tokens, completion_tokens, total_tokens, prompt_tokens_details.cached_tokens`) and finish
`stop|tool_calls|length`; `response.failed|error` → status 429 (`subscription_sharing_usage_limit_exceeded`,
`rate_limit_exceeded`), 503 (`…usage_unavailable`, `…user_unavailable`, `server_error`), 400
(`…unsupported_capability`, `invalid_request_error`), else 502. Streams end with `data: [DONE]`. Errors as
`{"error":{"message","type":"chatgpt","code"}}`. `skill_view` arguments: `name` is trimmed to `[A-Za-z0-9._/-]`.
Safety caps: output limit bytes = `max(max_tokens ?? 32000, 4000) * 8`; `idleLimit = 3,000,000` bytes of events
without progress → "runaway"; `pendingLimit = 16 MiB`; loop guard every `2048` produced bytes on a `16 KiB` history:
repeat = distinct 16-byte shingles in the last 4096 bytes < 10 %, echo = last 1024 bytes found twice earlier;
3 consecutive hits → cut with `finish_reason: "length"`. Argument caps that count as an instant loop:
`skill_view 512, skills_list 512, tool_search 2048, tool_describe 2048`.

### 2.7 ChatGPT sign-in (`ChatGPTAccount.swift`, `ChatGPTSignIn.swift`)

OAuth 2 authorization-code + PKCE with dynamic agent registration:
- `authorizeURL = https://auth.openai.com/api/accounts/authorize`, `tokenURL = …/api/accounts/oauth/token`,
  `jwksURL = https://auth.openai.com/.well-known/jwks.json`, issuer `https://auth.openai.com`.
- Loopback redirect: `http://127.0.0.1:<port>/auth/callback`, preferred port **1455**, else ephemeral; listens
  `timeout = 300` s; replies with a small HTML page.
- Authorize query: `client_id` (`dynamic_agent_client` until registered), `agent_name_hint=Telegram Dictator` (first
  time) or `login_hint=<email>`, `ext_agent_host_id` (`urn:uuid:<uuid>` per install), `response_type=code`,
  `redirect_uri`, `scope="openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"`,
  `resource=https://api.openai.com/v1`, `state`, `nonce` (32 random bytes b64url), `code_challenge` (S256 of a
  48-byte verifier), `code_challenge_method=S256`. `+` encoded as `%2B`.
- Callback: checks `state`; takes the issued `client_id` from the callback (must match a stored one); `POST tokenURL`
  form `grant_type=authorization_code, client_id, code, code_verifier, redirect_uri, resource`.
- Validates `id_token`: RS256 only, JWKS key by `kid`, `iss`, `aud ∋ client_id`, `nonce`, `exp` (60 s skew).
- Plan usage requires scope `chatgpt.tokens.use.direct` in the granted `scope`.
- Refresh: `grant_type=refresh_token, client_id, refresh_token, resource`; margin 300 s (proxy), 900 s (background
  renew); rotated refresh token saved; `expires_in` default 3600; failure backoff 60 s (keep using a still-valid
  token). Terminal errors `invalid_grant, invalid_refresh_token, token_expired, refresh_token_expired,
  refresh_token_invalidated, refresh_token_reused` → if the store holds a newer refresh token use it (one retry),
  else sign out (clear tokens, keep clientId/hostId/email) and fire `onSignInEnded`.
- Stored JSON (Keychain account `chatgpt`, fallback `chatgpt.spare` if the write fails; read picks the newer by
  `savedAt` stamp; 30 s cache): `{clientId, hostId, email, subject, idToken, accessToken, refreshToken,
  expiresAt (epoch s), scopes, savedAt}`.
- Models: `GET https://api.openai.com/v1/models` with the token; response `{"models":[{slug, visibility:"list", supported_reasoning_levels, default_reasoning_level}]}`.
- Error code → user text: `subscription_sharing_usage_limit_exceeded`, `…user_not_eligible` (needs Plus/Pro),
  `…usage_unavailable`, `…unsupported_capability`, `subscription_sharing_invalid_user`,
  `chatpass_v2_scope_not_authorized`, `chatpass_v2_invalid_authorization_context` (→ sign in again).
- GAP: these endpoints/params describe a ChatGPT "agent plan sharing" API, not the public OpenAI API; verify they
  exist for a Windows client before building on them.

WebSocket transport (`ResponsesSocket`, `ChatGPTSockets`): `wss://api.openai.com/v1/responses`, headers
`Authorization: Bearer`, `OpenAI-Beta: responses_websockets=2026-02-06`, optional `session_id`; max message 64 MiB.
Each request is one text frame = the Responses body + `"type":"response.create"`; events are the same JSON as SSE.
Pool: `maximumOpen 4`, `maximumAge 50 min`, `idleLimit 10 min`, `connectTimeout 6` s, first event 20 s (8 s on a
reused socket → retry on a fresh one), send timeout `max(20, bytes/(reused ? 100k : 20k))` s; keep-warm every 25 s
with `{"generate": false, "instructions":"Reply OK.", input "ok"}`, prewarm 3 on message / 2 while idle, stop
warming 4 h after activity or after 3 background failures (rest 5 min); pause 10 min after 3 pre-answer
rejections, connect-failure pauses 30 s, 120 s, then 10 min (memory 30 min). Events received before
`response.created` that are leftover outputs mark the socket dirty.

Image generation (`imageEndpoint`): API-key OpenAI provider → `<base>/responses` with the key; else needs vault
secret `OPENAI_API_KEY` and calls `https://api.openai.com/v1/responses` (model = config model for chatgpt/openai, else `gpt-5`).

### 2.8 CLI sign-ins inside the VM (`CLISignIn.swift`)

github (`gh auth login --web`, token → secret `GITHUB_TOKEN`), fly (`flyctl auth login`, → `FLY_API_TOKEN`),
railway (`railway login --browserless`, no secret). Runs detached in the VM under `$HOME/.harness/signin/<plugin>.{sh,log,code,pid}`,
polls the log for a URL / device code (`code[^:\n]{0,40}:\s*([A-Za-z0-9]{3,}(?:-[A-Za-z0-9]{2,})*)`), timeout 300 s,
exit 3 = CLI missing → install once. Tokens redacted in logs by
`(gh[opsur]_[A-Za-z0-9_]{16,}|github_pat_…|fo1_…|FlyV1 \S+)`.

---

## 3. Security layer

### 3.1 SecretStore (Keychain)

Generic-password items in the **login keychain**, service `org.telegram.agent-harness` (DEBUG env
`AGENT_HARNESS_KEYCHAIN_SERVICE`), `kSecAttrAccessibleWhenUnlockedThisDeviceOnly`. Accounts:

| Account | Content |
|---|---|
| `llm` (legacy), `llm-<provider>` | model API keys |
| `env` | **SecretVault** JSON `{"NAME":"value",…}` (names `^[A-Z_][A-Z0-9_]{0,63}$`) |
| `chatgpt`, `chatgpt.spare` | ChatGPT credentials JSON (2.7) |
| `mcp`, `mcp-unreadable` | remote MCP OAuth tokens JSON / aside copy of an unreadable blob |
| `google-<service>` | Google OAuth tokens |
| `phone-<provider>` | phone-call provider credentials |
| `telegram-bot-token`, `telegram-bot-owner` | own Telegram bot |
| `telegram-pairing-key` (owned) | 32-byte HMAC key, base64 |
| `state-seal` (owned) | sealed settings snapshot JSON |

"Owned" accounts: before use, the item's ACL is inspected (`KeychainOwnership.verdict`): readers must be trusted
applications whose designated requirement this binary satisfies. A **foreign** item (made by another app) is left
alone and the next generation `account.1` … `account.7` is used (`accountGenerations = 8`); an incident and journal
line `[keychain] the Keychain item … doesn't trust Dictator` are raised. Reads can be non-interactive
(`kSecUseAuthenticationUIFail`) → `unavailable(status)` instead of a prompt.

### 3.2 SecretVault

Cache 5 s. `request(name, reason, wait)` blocks the tool call (proxy wait `secretWait = 170` s) until the user pastes
it in the app (pending list, `onRequest`). Secrets reach the VM only as `/harness/secrets.env` (not in Lockdown);
`TGCLOUD_TOKEN` stays on the Mac. `redact()` is applied to every model request body, `/responses` bodies, error
text in the journal, tool results sent to learning (`onToolResults`, `onCompletionRequest`).

### 3.3 StateSeal (tamper-evident settings)

Sealed states (each has `sealObject`, `meet` = most restrictive merge, `strictest()`):
- `telegram-permissions` (`telegram-permissions.json`): `enabled, fullAccess, actions{name: deny|confirm|allow}, blockedChats, maxMessages (default 30)`.
- `mac-permissions` (`mac-permissions.json`): `enabled, scripts{name: rule}`.
- `config` (`ConfigGuards` ⊂ `config.json`): `lockdown, lockdownRestore{internet,autoApprove}, internet, autoApprove, dailyRequestLimit, providerConfigured`.
Strictness `deny 0 < confirm 1 < allow 2`; unknown → `deny`; `strictestDailyLimit = 100`.

Keychain `state-seal` value: `{"version":1,"files":{name: object},"extras":{…}}` (extras hold `pairingDeclines`
`{count,last}` and setup prompt limiter state). Marker file `<root>/seals/sealed` = "has been sealed once".

Algorithm on load (`resolveVerified`): canonical JSON (sorted keys) of the file state is compared to the last
trusted in-memory value, else to the sealed copy. Equal → trusted. Different → `resolved = edited.meet(base)`; if
`resolved == edited` the edit only tightens → adopted and re-sealed. Otherwise the file is copied aside as
`<stem>.rejected-<ms>.json`, rewritten to `resolved`, re-sealed, journal `[seal] … was changed outside Dictator;
the part that gives the agent more is ignored`, incident raised. App writes go through `didWrite` (re-seal). If the
Keychain is unreadable (locked) → `meet(memory ?? strictest())` and writes to guarded files are refused
(`refuseWhileLocked`). Seal missing but marker present → seal deleted → strictest applies until the user changes
settings in-app. First run: seal the launch state as-is.

### 3.4 PairingSeal (Telegram pairing)

`config.json` has `paired` and `pairingSeal`. `pairingSeal = base64(HMAC-SHA256(key, "dictator.telegram-paired.v1"))`,
key = 32 random bytes in Keychain `telegram-pairing-key`. State: `paired` only if the HMAC verifies; key missing →
`unpaired`; Keychain locked → `unverified`. `POST /v1/pair {accept, provider?…}` is accepted only while the app is
asking (`pairingRequested`), else `409`; keychain unusable → `503`. Unpair rotates the key (3 tries) else deletes it.
Pre-seal installs with `paired:true` and no seal are asked to pair again once.

### 3.5 InjectionGuard (taint tracking, not prompt pattern matching)

Model: a per-session **Exposure** `{readPrivate, readOutside, untrusted, guest, links, hosts, said (<=4000 chars),
granted, grantedHosts, trusted, pageLinks, network, outsideGeneration, touched}`. **Tainted = readPrivate AND
readOutside** ("lethal trifecta" style). Lifetime 6 h; persisted (sets trimmed after 1 h) in `guard-exposures.json`;
"windows" (tainted turn spans) in `guard-windows.json`.

Session origin from its key: `*-hook-*`/`hook-*` → hook; `automation-<n>` → watch, `automation-<n>-<m>` → schedule;
`background-task-|mission-|custom-agent-|memory-review-` → task; else chat. Hook/watch sessions ("triggered by
others") are **always tainted** and may only use `othersAllowed`: all telegram (except `addon_*` but
`addon_capabilities`), `memory.recall`, read-only task listings, `harness.status|list_models|telegram_permissions`, all media.
Unattributed calls (`unattributed-call`) are tainted if any session is.

Tool effects: telegram tools with rule `allow` = private+outside; `gmail.search|read`, `phone.transcript|status`,
`macmcp.call_mac_tool|get_mac_file|claude_code|claude_code_status`, `harness.recent_log` = private+outside;
`web.web_search|web_fetch|web_download`, `media.analyze_image|analyze_video|transcribe_audio`,
`tasks.ask_agent|ask_agents|list_background_tasks|mission_get` = outside; `memory.recall`, all `secrets` = private.
Built-ins reading private paths (`readsPrivate`: `~/.ssh`, `.gnupg`, `.aws`, `.config/gh`, `.netrc`,
`.git-credentials`, `*.env`, `/proc/<pid>/{environ,cmdline,fd,…}`, `~/uploads|downloads|mac-files`,
`~/.hermes/{.env,auth.json,state.db*,sessions,memories}`, `~/.harness/secrets.env`, home-level globs, `search_files` at/above home) = private.
User messages (`noteUser`) add their links/domains to `trusted/granted/hosts` and clear "no" decisions.

Checks (`check()` on every `/harness/<service>/<tool>`):
1. `telegram/batch` containing add-on calls → refused.
2. "restricted" session (answer posted in a chat others read) → only `restrictedTools` (telegram reads, web search/fetch, media analysis).
3. Hook/watch → only `othersMayUse`. Guest/public scope → only `telegram.read_messages|open_attachment`, `media.analyze_image|analyze_text|translate`, `web.web_search|web_fetch`.
4. If session is tainted (or unattributed, or persisting tool after reading outside):
   - `web_fetch|web_download`: URL with credentials refused; allowed if exact URL granted/trusted, host in user's
     hosts, host granted, publicly indexed, or seen on a fetched page. Otherwise ask; URLs that "carry data"
     (query > 64, path+query > 80, > 8 segments, any segment > 64, userinfo) are asked per exact address.
   - **persisting tools** (`memory.remember|update_memory|forget`, tasks hooks/schedules/agents/missions,
     `harness.add_vm_server|install_packages|set_internet|set_model|…`, `plugins.install_plugin|connect|create_plugin`,
     telegram add-on management) → ask; decision key `session|router:service/tool|g<outsideGeneration>`.
5. Results of outside tools are **fenced**: `<untrusted_tool_result|untrusted_messages_*|data_*` lookalike tags in the
   result are defused (`<` → `‹`), and `fence: <12-hex nonce>` is added. Telegram calls get `_tainted` and `_said`
   (last 2000 chars of what the user said) so the Telegram side can enforce its own rules.

Built-ins (`POST /harness/builtin`): classes `run` (terminal, execute_code, process_manage, computer_use, browser_*,
write_file, patch, delegate_task) are allowed (IntegrityWatch handles them); `persist` (skill_manage, memory,
cronjob_manage, manage_connections, kanban_*) ask when tainted/outside; read-only set always allowed. If the guard
plugin looked off, or integrity checking is broken in a tainted session, run/persist built-ins are refused.

Egress (`/harness/egress`): `openrouter.ai` always blocked from the VM (Hermes model catalog); maintenance hosts
during updates; developer hosts always open (`github.com, githubusercontent.com, codeload.github.com, gitlab.com,
bitbucket.org, codeberg.org, pypi.org, pythonhosted.org, registry.npmjs.org, registry.yarnpkg.com, crates.io,
static.rust-lang.org, proxy.golang.org, sum.golang.org, deb.debian.org, security.debian.org, deb.nodesource.com,
dl.google.com`); download-only hosts and loopback open; `nousresearch.com` background blocked. If no tainted
session is running → allow (and mark a single running session as "outside"). Else ask
"Let the agent's computer connect to <host>?" (DNS lookups are refused immediately and asked in the background).

Approval engine (`answer()`): key `session|kind|key`; one card on screen per session, others queue and are shown
combined ("combined" kind never remembered); yes remembered 10 min, no 15 s, unanswered 60 s; an unanswered
question silences the session 10 min until the user writes again; a "no" drops the queue behind it. Evaluation
chats are auto-declined. Delivery order (`guardian.ask`): RememberedAnswers → own Telegram bot `askInPlace` →
Telegram app action `harness_approve` `{title,text,_host:true,_account}` (timeout 185 s; reply `{approved, answered}`)
→ Mac dialog `confirmMacScript`.

### 3.6 Lockdown (`LockdownPolicy`, `Harness+Lockdown`)

`applyLockdown(true)` saves `lockdownRestore {internet, autoApprove}`, sets `internet=false, autoApprove=false`
(sealed). Effects: services `mac, macmcp, gmail, phone, web, secrets, plugins, widgets` off; `harness` only
`status, list_models, set_model, telegram_permissions, mac_script_rules, show_window, recent_log, list_vm_servers,
block_chat`; `tasks` only listing/pausing/removal + `ask_agent(s)`, `delegate_to_agent`, `start_background_task`;
telegram only tools whose rule is `allow` minus interactive (`widget_*`, `mini_app_*`, `player_control`, …) and
add-on building tools. `secrets.env` empty; remembered "allow" answers ignored; Serverless deploy refused. Refusal
text: `Lockdown Mode is on in Telegram › Privacy and Security: <service>/<tool> is turned off…`. The VM restarts
when idle. Status JSON `{"enabled","restarting","disabled":[summary lines]}`.

### 3.7 RememberedAnswers / confirmations

File `remembered-answers.json`: pretty JSON array of `{key, script, title, allowed, at(ISO8601)}`. Key =
`script + "\u{1F}" + (subject ?? title)` (`MacConfirmation.memoryKey`); guard approvals use script
`guard-<kind>` and subject = host for `web`/`network`; `accessibility` and `combined` never remembered. In Lockdown
a remembered allow is set aside and the user is asked.

### 3.8 PermissionChanges (CLI loosening needs approval)

`POST /v1/permissions/apply {"target":"telegram"|"mac","arguments":[…]}` on `agent.sock`: computes "loosenings"
(off→on, fullAccess on, rule rank up, unblock chat, larger maxMessages); if any, shows a Mac confirmation
"Loosen the agent's Telegram rules?"; declined → `403 {"error":"declined on the Mac","changes":[…]}`. Without the
app running, the CLI may only tighten. `config set internet|autoApprove on` counts as loosening.

### 3.9 PendingRequests (crash-safe replay; not approvals)

`pending-requests.json`: `[{id, chat, key, text, remember, received, attempts, history?, turn?, retryAt?,
interruptedLink?, memoryText?, words?}]`. Replayed after restart/reconnect with a prefix note
(`resumedNote` / `reconnectedNote`), `maxAttempts 3`, `maxAge 6 h`, backoff `10 s × attempts`; stale entries tell the
chat it couldn't get back to the message.

### 3.10 Journal, incidents, diagnostics

- **Journal** `~/Library/Application Support/AgentHarness/journal.log`, mode 0600, line format
  `<ISO8601 with fractional seconds> [<channel>] <message>\n` (also echoed to stdout), rotated at **5 MiB** to
  `journal.1.log` (one generation). Channels seen: `llm, proxy, guest, tools, secrets, guard, seal, pairing,
  chatgpt, keychain, confirm, config, client, router, recipes, usage, diagnostics, telegram-bot`.
- **Incidents** `incidents.json`: `[{id(UUID), date, title, detail, count, resolved?, lasting?}]`, max 20, same open
  title within 600 s coalesces (count++). Non-lasting ones resolve on `resolveOpen()`.
- **Crash reports**: scans `~/Library/Logs/DiagnosticReports/*.ips` for `Dictator-`/`Teleharness-`, `bug_type
  "309"`, bundle `org.telegram.agent-harness`; max 5; high-water mark in UserDefaults `crashReports.handledUntil`.
- **Diagnostics zip** `Dictator-diagnostics-yyyyMMdd-HHmm.zip`: journal (+.1), VM console logs, <= 10 reports from
  the last 14 days, redacted `config.json`/`dictation.json`, `summary.json` (versions, machine, status, model,
  vm, plugins, incidents, counts). Redaction: keys ending `key|token|secret|password|credential(s)|cookie(s)` or
  containing `password|passwd|apikey|api_key|authorization|bearer|privatekey|private_key|secret` (except `hotkey`),
  and string values >= 20 chars starting `sk-, xai-, ghp_, gho_, github_pat_, glpat-, AIza, Bearer , eyJ` → `[redacted]`.

### 3.11 IntegrityWatch (undo persistence by tainted turns, VM-side)

For turns that read others' text, a Python script (`/usr/bin/python3 -I -S -c <script> <mode>`, exec'd in the VM)
fingerprints "startup surfaces" before and after: files `.bashrc … .gitconfig`, globs `.harness/*.py`,
`widgets/*/handler`, `site-packages/*.pth|*customize.py`, trees `.local/bin (3000)`, `.config/systemd/user (500)`,
`.config/autostart (300)`, `.hermes (9000)` minus a skip list, plus pseudo-entries `@crontab, @atq, @units,
@hermes-agent, @hermes-bytecode, @toolchain:*`. Entry `{t kind, m mode, h hash, s size, k link, o stored}`; object
store `~/.harness/integrity/objects` (object <= 512 KiB, store <= 48 MiB, timeout 20 s). Changes in vector files
(`.hermes/config.yaml, .env, SOUL.md, auth.json, cron/jobs.json`), vector trees (plugins, hooks, skills, memories,
…), manifests, code suffixes or executables are reverted unless exempted by an approved persist call; the user is
told and may keep them; a changed Hermes install blocks the gateway. Leftover processes of the turn's "window" are
swept (`killAfter 30 min`). Windows port: only relevant if the agent sandbox is again a Linux VM/container.

---

## 4. Tool learning and turn recipes (reimplementable)

Wiring: `proxy.onCompletionRequest(body)` → `recipes.note(body)` + `learning.note(body)` (parse the last user
message and the tool calls/results after it); `proxy.tools.onCall` → `learning.observe(service, tool, seconds, ok)`;
before sending a user message `link.recipeHint(chat, text)` → `learning.hint(...)` (text block prepended to the
message); after the answer `link.onAnswered(chat, text)` → `learning.finish` + `recipes.learn`.

Shared helpers: `words(text)` = lowercase runs of letters/digits split at letter/digit boundaries, all-digit token →
`"#"`, length > 1. `stripped(text)` removes the eval preamble and leading `[...]\n\n` blocks. `succeeded(output)`:
unwrap `<untrusted_tool_result …>…</untrusted_tool_result>`; false if it starts with `error`, contains
`"ok": false`/`"success": false`, has non-empty `error`, or `exit_code != 0`. Lookups (`tool_search, tool_describe,
skill_view, skills_list`, `*_guide`, `list_*tools`) are counted, not recorded. Bridged calls: `tool_call` arguments
`{"calls":[{name, arguments}]}` (string or object) are expanded.

### 4.1 ToolLearning — `tool-learning.json`

State `{lessons[], profiles{tool: {calls, failures, timed, seconds, slowest, schema, words{w:n}, used}}, nextId,
paused?, requests?, frequency{w:n}?, retired{"tool\u0001signature": date}?}` (ISO8601 dates, sorted keys).
Tool key: lowercase, collapse `__`, drop `mcp_` prefix, `…call_mac_tool` + `"." + inner tool`.

Constants: `maximumLessons 200, lessonsPerTool 6, injectedLessons 4, injectedPerTool 2, predictedTools 3,
wordsPerTool 60, pitfallEvidence 2, retireAfter 2, argumentLimit 240, errorLimit 160, pendingLimit 24, lifetime 90 d,
similarity 0.3, coverage 0.35, vocabulary 4000`. Ignore lists: environmental (`declined, the user must, not
connected, … permission, daily limit, blocked, secret chat, no longer available, rejected the last`), missing target
(`isn't in, doesn't exist, no such, not found, was deleted`), transient (`try again, timed out, timeout,
temporarily, rate limit, too many requests, unavailable, connection reset`).

Learn (per finished turn): bump `requests`, word `frequency` (keep top 4000); per call bump profile calls/failures;
add request words to each used tool's `words` (keep top 60). For each failed call with a non-environmental error,
`signature(error)` = lowercase, quoted spans → `…`, digit runs → `#`, whitespace collapsed, 80 chars. Fix = a later
call to the same tool that succeeded (or failed environmentally, not "rejected the last") with similar arguments
(old keys ⊂ new keys, or Jaccard of words >= 0.3). Skip transient errors unless the fix used identical arguments
(→ "retry" lesson); skip missing-target errors without a fix. Arguments rendered as sorted JSON (<= 240 chars) or,
for unsafe tool names (contains `send, delete, remove, forward, pay, …, write, update, create, add_, approve, join,
invite`), keys only. Same tool+signature → `seen++`, update example/fix.
Lesson ready: fix (non-retry) seen >= 1, else seen >= 2. Retired: `harmful >= 2 && harmful > helpful` (remembered
90 d). Score = `2·helpful − 3·harmful + min(seen,5) + (fix ? 1 : 0)`. Prune: drop > 90 d with 0 helpful; top 6 per
tool; top 200 overall.
Credit: for injected lessons, a later failure with the same signature → harmful++; any success → helpful++.
Drift: tool schema hash (`sha256(sorted parameters)[:6]` hex) changed → drop that tool's lessons and recipes.
Predict tools for a new message: for each profile, `common` words >= min(2, n); specificity =
`Σ used(w)/max(freq(w), used(w)) / n`; keep >= 0.35; top 3. Hint = recipe tools + predicted tools → up to 2 lessons
per tool, 4 total, as
`[Lessons from earlier tool calls in this harness; follow them when you call these tools, and ignore the ones that don't apply:\n- …]`.

### 4.2 TurnRecipes — `recipes.json`

`[{chat, request, steps:[{name, arguments}], date, uses?, misses?}]`. Constants `maximumRecipes 300, maximumSteps 4,
maximumArguments 600, maximumRequest 300, pendingLimit 24, threshold 0.6, retireAfter 2, lifetime 30 d`.
Learn: only successful, "safe" bridged `tool_call` steps (no lookups, no unsafe verbs in name/tool/action/command/method),
deduped, max 4; consecutive same-call steps differing only in count keys (`limit, count, max, max_results, top, n,
size, page_size`) collapse to the last; one recipe per normalized request (sorted words) per scope (`eval`|`user`).
Match: words >= 2, text <= 600; for recipes in scope < 30 d: `common >= 2`, meaningful (minus stop words and
function words) >= 2 with one >= 4 chars; score = `common / min(|a|,|b|)` >= 0.6; best wins. Credit: if a recipe's
tools were used, success → uses++, else misses++; retired when `misses >= 2 && misses > uses`. Block text:
`[Shortcut from an earlier turn: the request “…” was done with these tool calls, and they worked:\n1. tool_call {…}\n…]`.

---

## 5. Windows mapping (Python host)

### 5.1 Secrets: Keychain → DPAPI / Credential Manager

- Keep the same logical accounts (3.1) under one service name, e.g. `Dictator` / `org.telegram.agent-harness`.
- **Size trap:** Credential Manager generic credentials cap the blob at `CRED_MAX_CREDENTIAL_BLOB_SIZE` = 2560 bytes.
  `env` (whole vault), `chatgpt` (id/access/refresh JWTs), `mcp`, `google-*`, `state-seal` can exceed it. Recommended
  layout: one random 32-byte master key in Credential Manager (`keyring.set_password("Dictator","master",b64)` or
  `win32cred.CredWrite`, `CRED_PERSIST_LOCAL_MACHINE`), and each account stored as a file
  `%LOCALAPPDATA%\Dictator\secrets\<account>.bin` = `CryptProtectData(json, entropy=master, CRYPTPROTECT_UI_FORBIDDEN)`
  (`win32crypt`), or AES-GCM with the master key (`cryptography`). Small items may go straight into Credential Manager.
  Check the exact limits of the `keyring` version you pin.
- `kSecAttrAccessibleWhenUnlockedThisDeviceOnly` ≈ DPAPI CurrentUser scope (bound to the user's logon secret, not
  roamed if you avoid `%APPDATA%` roaming and use `CRED_PERSIST_LOCAL_MACHINE`).
- **No per-app ACL on Windows:** any process running as the same user can read Credential Manager and call
  `CryptUnprotectData`. So `KeychainOwnership` / account generations have no equivalent — drop the generations
  mechanism, but keep a MAC inside each blob (HMAC with the master key) to detect blobs written by someone else.
  The StateSeal and PairingSeal then defend against naive file edits (and the sandboxed agent, which never runs on
  the host), not against same-user malware. If stronger is wanted: run the security core as a Windows service under
  its own virtual account (`NT SERVICE\Dictator`), keep keys under that account's DPAPI and files ACL'd to it, and
  let the UI talk to it over an ACL'd pipe. Document whichever threat model you choose.
- "Keychain locked → unverified/strictest" maps to "DPAPI/credential read failed" (e.g. profile not loaded); keep
  the same strictest-fallback semantics.

### 5.2 Peer checks: `LOCAL_PEERTOKEN` + code requirement → named pipe + Authenticode

- Replace `agent.sock` with a named pipe `\\.\pipe\Dictator-<user SID>` created with a protected DACL: `D:P(A;;GA;;;<user SID>)(A;;GA;;;SY)`
  (pywin32 `win32pipe.CreateNamedPipe` + `SECURITY_ATTRIBUTES`; use `FILE_FLAG_FIRST_PIPE_INSTANCE` to stop pipe
  squatting, `PIPE_REJECT_REMOTE_CLIENTS`).
- Peer identity: `GetNamedPipeClientProcessId` → `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` (keep the handle
  open during the check to avoid PID reuse) → `QueryFullProcessImageNameW` → `WinVerifyTrust`
  (`WINTRUST_ACTION_GENERIC_VERIFY_V2`, revocation per policy) → read the signer (`CryptQueryObject` /
  `WTHelperProvDataFromStateData`) and compare the leaf certificate thumbprint or subject + publisher to an allow-list
  (Telegram Desktop's signer, your own app's signer). Also check `GetNamedPipeClientSessionId` = own session and
  impersonate (`ImpersonateNamedPipeClient` + `GetTokenInformation(TokenUser)`) to confirm the same user SID.
- Equivalents of the macOS clauses: "hardened runtime / no get-task-allow" has no direct analogue; nearest is
  refusing clients whose image is in a user-writable directory unless signed, and (optionally) checking
  `GetProcessMitigationPolicy` / that the process isn't being debugged (`CheckRemoteDebuggerPresent`). Build floor
  ("Telegram build >= 283390") → read the PE version resource (`win32api.GetFileVersionInfo`).
- Route scopes stay the same (`ClientPeer.publicRoutes = GET /v1/status`, setup routes for the CLI tool, everything
  for trusted apps). Debug override env var only in dev builds.
- The client should also verify the server: open the pipe, `GetNamedPipeServerProcessId`, same Authenticode check.
- Fallback if a pipe is impractical (e.g. Telegram can only do TCP): 127.0.0.1 TCP with
  `GetExtendedTcpTable` to map the remote port to a PID, then the same signature check, plus a per-boot bearer token
  stored in a file ACL'd to the user.

### 5.3 VM channel: vsock → Hyper-V socket or loopback + tokens

- The macOS "privileged = guest source port <= 1023" rule depends on vsock. On WSL2/Hyper-V use `AF_HYPERV`
  sockets on the host (service GUID derived from port 8080 via the vsock template GUID `xxxxxxxx-facb-11e6-bd58-64006a7986d3`)
  and `AF_VSOCK` in the guest; the guest-side source-port check still works there.
- With Docker Desktop (the `hermes-docker` study), the container reaches the host over NAT
  (`host.docker.internal`): source ports and IPs are meaningless. Replace with **role tokens**: a random token per
  boot for the agent, and a second one readable only by root-owned guest services (egress relay, guardian), sent
  as a header (e.g. `X-Harness-Role`), checked with `hmac.compare_digest`. Bind the proxy to the Docker/WSL vEthernet
  address, not `0.0.0.0`, and firewall it (`New-NetFirewallRule` allowing only that interface).
- Egress control (`/harness/egress`) needs an in-sandbox relay as on macOS: e.g. a Docker `internal: true` network
  plus a proxy container that asks the host per CONNECT/DNS.

### 5.4 Files, permissions, paths

| macOS | Windows |
|---|---|
| `~/Library/Application Support/AgentHarness/` | `%LOCALAPPDATA%\Dictator\` (not roaming) |
| `journal.log` 0600, rotate 5 MiB | same; ACL via `win32security.SetFileSecurity` with protected DACL (user + SYSTEM), or create the data root once with that DACL and let children inherit |
| `config.json`, `telegram-permissions.json`, `mac-permissions.json`, `remembered-answers.json`, `incidents.json`, `pending-requests.json`, `usage.json`, `tool-learning.json`, `recipes.json`, `guard-exposures.json`, `guard-windows.json`, `seals/sealed` | same names; atomic writes via temp file + `os.replace` |
| `open(..., O_CREAT, 0o600)` | `CreateFileW` with `SECURITY_ATTRIBUTES` (pywin32) or set the DACL right after creation |
| `/usr/bin/open <https url>` | `os.startfile(url)` / `webbrowser.open`, https only |
| `.ips` crash reports | WER LocalDumps (`HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\Dictator.exe`, needs admin) or `faulthandler` + `sys.excepthook` writing to `%LOCALAPPDATA%\Dictator\crashes` |
| `ditto -c -k` | `zipfile` |
| UserDefaults | a small JSON or `HKCU\Software\Dictator` |
| `sysctl hw.model` | `platform`, `wmi`/`GetSystemInfo` |

### 5.5 Proxy implementation notes for Python

- Use `asyncio` (raw `asyncio.start_server` or `aiohttp.web`) for the proxy so SSE passthrough, long-polls (55 s) and
  peer-hang-up detection (`transport.is_closing()` / reader EOF) are natural; enforce 64 KiB headers / 64 MiB body.
- Upstream: `httpx.AsyncClient(http2=False, timeout=httpx.Timeout(600, connect=…), limits=max 4 per host)`, stream
  with `client.stream()`; implement first-byte (45 s) and idle (240/300 s) timers yourself.
- WebSocket: `websockets` with `additional_headers` (`OpenAI-Beta`, `Authorization`), `max_size=64 MiB`.
- OAuth loopback: bind `127.0.0.1:1455` (fall back to port 0); no firewall prompt for loopback.
- JWT check: `PyJWT` + `PyJWKClient(jwks_url)`, `algorithms=["RS256"]`, `audience=client_id`, `issuer`, `leeway=60`, check `nonce`.
- Redaction: a byte search over the encoded body for each secret and its JSON-escaped forms (`json.dumps(v)[1:-1]`
  with and without `/` escaping) — longest first.

---

## 6. Gaps and cautions

- `embeddings` is allowed by code but not listed in docs/architecture.md; decide deliberately.
- `/harness/guardian/claim` is in `rootOnly` but has no explicit case; it falls through to the generic
  `POST /harness/<service>/<tool>` route (service `guardian`, which is not a registered tool service → 404). Nothing
  else in `Sources/` references the path; treat it as reserved/dead.
- ChatGPT plan OAuth (`dynamic_agent_client`, `ext_agent_host_id`, `chatgpt.tokens.use.direct`,
  `responses_websockets=2026-02-06`, `x-codex-turn-state`) are private/beta interfaces; availability to a third-party
  Windows client is unverified.
- Anthropic is called through its OpenAI-compatible `/v1/chat/completions` (Bearer + `x-api-key`), so `thinking` /
  `output_config` fields depend on that compatibility layer.
- Model ids in the tables (claude-*-5-5, gpt-6.1-sol, glm-5.3 …) are the repo's; refresh them for the port.
- Telegram-side enforcement (`_tainted`, `_said`, action rules, `harness_approve`) lives in the Telegram client,
  not in this repo's host core; the Windows port needs an equivalent client or bot path.
- Same-user threat model on Windows is weaker than the Keychain-ACL model (5.1); say so in the product docs.
- InjectionGuard has more surface than covered here (public scopes, command reads, windows/delegation linger
  15 min, redirect gates, built-in decision regeneration); port `InjectionGuard.swift` (2089 lines) file by file.
