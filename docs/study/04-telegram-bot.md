# 04 — Remote-control Telegram bot (Dictator → Windows/Python)

Sources (`D:\Dev\harness\upstream-dictator`): `Sources/HarnessCore/TelegramBot/*`, `GuestMiniApps.swift`,
`Tools/MiniAppTools.swift`, `HarnessController+TelegramBot.swift`, `Harness+ServerlessProxy.swift`, `/v1/confirm` in
`ClientServer.swift`, `Tests/HarnessCoreTests/TelegramBot*Tests.swift`, `Tests/MiniAppTemplate/*`,
`plugins/telegram-miniapp.md`, `docs/architecture.md` (Remote control bot), `en.lproj/Localizable.strings`.

The bot is pure HTTPS against the Bot API; nothing in it is macOS-specific except the Keychain, `Locale.preferredLanguages`
and the Mac confirmation panel. It ports 1:1.

> **API caveat.** The code relies on Bot API features newer than most libraries model: `sendMessageDraft`,
> `sendRichMessageDraft`, `sendRichMessage` / `rich_message` on `editMessageText`, ephemeral group messages
> (`ephemeral_message_id`, `editEphemeralMessageText`, `editEphemeralMessageReplyMarkup`, `is_ephemeral` commands,
> `ephemeral_message_parameters.receiver_user_id`), guest mode (`guest_message` update, `answerGuestQuery`,
> `supports_guest_queries`), button `"style": "success"|"danger"`. Every one of them degrades gracefully (see each
> section). The Python port must send arbitrary methods/fields → raw HTTP client (section 22).

## 1. Component map

`TelegramBotAPI`/transport: HTTP, multipart, download, error mapping, plain fallback · `Token`/`Redaction` ·
`Machine`/`Backoff`: lifecycle · `Runner`: the single poller, update → effects, turns, confirmations, group/inline/guest
· `Inbox.classify`/`Pairing`/`Refusals`: who is heard · `ReplyStream`: streamed answer in the owner DM ·
`SingleReply`: streamed answer into one existing message (ephemeral/inline) · `Markdown`/`Formatted`/`Entity`:
Markdown → text + UTF-16 entities, splitting · `Media`/`Outgoing`/`Form`: media in/out · `Confirm`/`ConfirmDesk`/
`RemoteAsk`: ✅/✖️ first-answer-wins · `Ephemeral.swift`: group commands, inline, guest, held answers, chat ids ·
`SecurityLog` · `MiniApp`/`ServerlessDeployProxy`/`MiniAppTools`/`GuestMiniApps` · `Harness+TelegramBot`
(`TelegramBotTurn`): POST `/v1/message` to the in-process agent server, NDJSON reader.

Threads in Swift: one **poll loop** thread; serial queues `turns` (one agent turn at a time, FIFO), `outbox`
(fire-and-forget sends/edits), `replies` (serializes every stream mutation), `securityQueue`. Every async piece
captures the **generation** counter and the owner; `isCurrent(owner, generation)` = running ∧ same owner ∧ same
generation. Anything stale is dropped silently (with a journal line).

## 2. Token, secrets, settings

- Token stored in the Keychain account `telegram-bot-token`; owner in `telegram-bot-owner` as JSON
  `{"userId","chatId","name","username"?,"paired": ISO-8601}`. Never in config, never in the journal.
- Settings file `<root>/telegram-bot.json`: `{"enabled": bool, "offset": int64?, "inlineFeedback": bool?}` (atomic write).
- `normalize` = trim whitespace/newlines. `isPlausible`: exactly one `:`; left 5–16 ASCII digits; right 30–64 chars of
  `[A-Za-z0-9_-]`. Regex equivalent `^\d{5,16}:[A-Za-z0-9_-]{30,64}$`. Every transport call re-checks plausibility
  and fails `.unauthorized` without network if it fails.
- Redaction regex `[0-9]{5,16}:[A-Za-z0-9_-]{30,64}` → `[bot token]`; applied to every `.network`/`.refused` description,
  failure notes sent to Telegram, and `send.failed` text.
- `setToken(raw)`: implausible → error "That doesn't look like a bot token. Copy the whole token @BotFather sent, like
  123456789:AA…". If the value **changed**: forget owner in Keychain *first*, then store token; then revoke (section 15),
  `bot=nil`, `conflictAt=nil`, `offset=nil`, `inlineFeedback=nil`, save. Same token → only "saved again". If enabled
  and (changed or not running) → (re)start. If the Keychain write fails: reload, and if the owner is already gone,
  revoke anyway; error "The token couldn't be saved in the Keychain: …".
- `removeToken()`: stop, delete token+owner, revoke, `settings = defaults` (so `enabled=false`), save.
- `setEnabled(b)`: persist; on+token+not running → start; off → stop. Switch without token does nothing.
- Validation: on start the machine is `validating` → `getMe` (20 s). Result must have `is_bot=true` else `.malformed`.
  Stores `bot` (id, username, `supports_inline_queries`, `supports_guest_queries`, `can_join_groups`). Then (outbox)
  `registerCommands` + `getWebhookInfo` summary to the journal. `refreshIdentity()` re-runs `getMe` on demand.
- `identity` (served at `GET /v1/telegram-bot`): `{username, user_id, inline, guest, paired, running}` where
  inline/guest are true only while running ∧ validated ∧ bot supports it.
- `status` for the UI: enabled, hasToken, state, bot username, error (localized), owner, active pairing code, busy
  (turn running), inline, guest, inlineFeedback, `pairingBurned` (= no owner ∧ code burned), `conflict` (date if a 409
  happened < 3 h ago).

## 3. HTTP layer and error mapping

Transport: `POST https://api.telegram.org/bot<token>/<method>` with JSON body, `Content-Type: application/json`.
Ephemeral session, no cookies/cache, ≤4 connections per host, `cancelAll()` cancels every in-flight task (used to kill
the long poll at once). Uploads: multipart (section 13). Downloads: `GET /file/bot<token>/<path>`; path must be
"safe": non-empty, ≤256 chars, not starting `/`, no `..` segment, ASCII 0x21–0x7E, no `?`, `#`, `\` (else
`.malformed`); percent-encode; non-200 → `.server` (≥500) or `.refused(code,"HTTP n")`; body larger than `limit` →
`.tooBig`.

Timeouts: default 20 s; `getUpdates` = poll timeout + 15 s; `sendChatAction`, `answerCallbackQuery`, drafts,
`answerInlineQuery`, `answerGuestQuery`, ephemeral send, `editEphemeralMessageReplyMarkup` 10 s; `getFile` 30 s;
rich send/edit 30 s; download 120 s; upload 300 s.

`TelegramBotAPIError.from(status, body)` — exact order:
1. `status == 200 && body.ok == true` → success, value = `body.result` (missing → `.malformed`).
2. `code = body.error_code ?? status`, `description = body.description ?? "HTTP <status>"`.
3. `code == 413` or (`code == 400` and description contains "file is too big", case-insensitive) → `.tooBig`.
4. `code == 404` and description contains "method not found" → `.refused(404, d)` (a missing method is NOT a bad token).
5. 401 or 404 → `.unauthorized`; 409 → `.conflict(d)`; 429 → `.rateLimited(parameters.retry_after ?? 5)`;
   ≥500 → `.server(code)`; non-JSON with status 200 → `.malformed`; else `.refused(code, d)`.

Transient (retry with backoff): conflict, rateLimited, server, network, malformed. Fatal: unauthorized, refused,
cancelled, tooBig. `isRejectedFormatting`: 400 and description contains `entit` / `can't parse` / `rich message` /
`markdown`. `isNotModified`: 400 containing "message is not modified" → every edit treats it as **success**.

`withPlainFallback`: sendMessage / editMessageText / sendEphemeral / editEphemeral / editInline — if the call fails with
`isRejectedFormatting` and entities were non-empty, retry once with the same text and no entities.
All text sends carry `link_preview_options: {is_disabled: true}`. **No `parse_mode` is ever used — formatting is
always `entities`.**

`getWebhookInfo` → `{host: url host or nil if url=="" ("an unreadable address" if unparsable), pending, allowed_updates?,
last_error_message?}`; `summary(wanted)` e.g. "no webhook, updates come by polling; 2 waiting; Telegram doesn't send
guest_message yet" / "a webhook is set to example.com, so polling gets no updates; 0 waiting; last delivery error: …"
(never the URL path, which may contain a secret).

## 4. State machine, backoff, poll loop

States: `off`, `validating`, `polling`, `backoff(until)`, `failed(reason)`. `isRunning` = validating|polling|backoff.
Transitions (anything else is ignored and returns false):
- any + `stop` → off (attempt 0, validated false, lastError nil)
- off|failed + `start` → validating
- validating + `validated` → polling (validated = true)
- polling + `polled` → (attempt 0, lastError nil)
- validating|polling + `rejected(r)` → failed(r) — not retried until token or switch changes
- validating|polling + `transient(e)` → attempt += 1, backoff(until = now + delay)
- backoff + `elapsed` → polling if validated else validating (a polling error does NOT re-run getMe)

`delay(attempt, retryAfter)` = `max(min(cap, base·2^(min(attempt,30)−1)), min(retryAfter ?? 0, 3600))`,
base 1 s, cap 60 s → 1,2,4,8,16,32,60,60…; retry_after 17 → 17; attempt 7 with retry 3 → 60; retry 100000 → 3600.

`startLocked`: generation += 1, drop open album, machine stop+start, `cancelAll()`, wake waiters; spawn the loop
thread only if none is looping (**exactly one getUpdates in flight ever**; tests assert `maxParallelPolls == 1`
across rapid on/off/token flips). `stopLocked`: generation += 1, album nil, machine stop, cancelAll.

Loop body (holds the lock except around network calls; re-checks `generation` after every call and `continue`s if
it changed; `.cancelled` → continue):
- `backoff(until)`: wait on the condition until `until` (or a wake), then `elapsed`. `retryNow()` fires `elapsed` early.
- `validating`: `getMe` (section 2). Failure → `report(error)`.
- `polling`: `timeout = album open ? min(25, 1) : 25`; `getUpdates(offset?, timeout, allowed_updates =
  ["message","callback_query","inline_query","chosen_inline_result","guest_message"])`. First poll has no `offset`.
  On success: `polled`; `conflictExplained=false`; `lastPolled=now`; `offset = max(update_id)+1` if
  `max ≥ (offset ?? 0)` and **persist immediately** (ignored updates are confirmed too); compute effects for every
  update; flush the album if `now − album.last ≥ 0.8 s`; notify UI; perform effects (outside the lock).
- `report(error)`: remembers it for status; 409 sets `conflictAt = now` (UI shows it 3 h); transient → backoff, fatal →
  failed; journal "getUpdates failed (attempt n): …".
- On the **first** 409 of an outage: `explainConflict` (outbox): `getWebhookInfo`; if a webhook host is Telegram
  Serverless (`cloud.telegram.org`, `tgcloud.ai`, `*.tgcloud.ai`) **and** the owner confirmed Serverless for this
  `botId:ownerId` → `deleteWebhook(drop_pending_updates=false)` + `retryNow()`; otherwise journal a conflict note
  ("another program is reading this bot with getUpdates…" / "a webhook is set to <host>…").
- `pollingVerified(since)`: true if a poll succeeded after `since`, or a poll started after `since` has been
  outstanding ≥ 2 s (`pollAccepted`) — used after webhook removal.

After `validated`, `registerCommands`: `setMyCommands` for scope `{"type":"all_group_chats"}`, once without language
and once per UI language (`ru, uk, es, it, fa`), commands `ask`, `tldr`, `draft` each with `"is_ephemeral": true` and a
localized description ("Ask the agent anything, with this chat as context", "Summarize this chat's recent messages",
"Draft a reply for this chat"). Stops at the first failure.

## 5. Pairing

- `beginPairing()` needs a token and no owner (errors "Add the bot token first." / "The bot is already paired. Unpair
  it first."). Code: 8 chars from `ABCDEFGHJKLMNPQRSTUVWXYZ23456789` (32 symbols, no I/O/0/1 → 40 bits), CSPRNG with
  rejection sampling (falls back to system RNG if the secure source fails). Display `ABCD-EFGH`. Lifetime **600 s**.
  A new `begin` replaces the code and clears `burned`. `cancelPairing()` clears both.
- The owner sends `/pair <code>` or opens `t.me/<bot>?start=<code>` (→ `/start <code>`). `/pair@botname CODE` works.
  Only when **no owner** and the argument is non-empty; `/start` alone is a stranger.
- `attempt(text, sender, now)`:
  1. drop per-sender failures older than 600 s; sender with ≥ 5 recent failures → `limited` (not even checked; the
     right code is refused too; other senders unaffected).
  2. no code → `noCode`; expired → clear code, `expired`.
  3. `normalize` = uppercase, keep only alphanumerics (dashes/spaces/case don't matter); must be 8 chars all from the
     alphabet else `malformed` — **malformed does not count as a guess** (deep links like `/start promo` never burn it).
  4. constant-time compare → match: clear code + sender's failures → `paired`.
  5. wrong: record sender failure, `code.failures += 1`; at **20** failures the code is deleted, `burned = true`
     (UI says it stopped working; even the right code then gets `noCode`).
- Paired: owner = `{userId: from.id, chatId: chat.id, name: "First Last" or "@username" or id, username, paired: now}`
  saved to Keychain; if saving fails nothing is sent. Reply (only reply a non-owner ever gets):
  "Paired. Messages you send here now go to Dictator on your Mac, and its replies come back here."
- Wrong code: security-log "Pairing attempt with a wrong code", journal line, **no reply**. Any other non-paired
  outcome: security-log "Pairing attempt while pairing is closed", stranger journal line, no reply.
- `unpair()`: remove owner from Keychain, revoke (section 15). The former owner becomes a stranger.

## 6. Who is heard (exact `classify` rules)

Update dispatch order in `effectsLocked(update)`:
1. `callback_query` → owner (`from.id == owner.userId`) → `.callback`; else stranger: journal-throttled, security-log
   "Button press from someone else"; only if it is a guest review/question button (`g:…`) and owner exists and the
   per-sender press throttle allows → `answerCallbackQuery("Only the bot's owner can confirm this.")`; otherwise silence.
2. `inline_query` → section 17. 3. `chosen_inline_result` → section 17. 4. `guest_message` (parsable) → section 18;
   unparsable `guest_message` (from a channel/anonymous admin/bot) → journal-throttled, ignored (does not touch albums).
5. Otherwise `TelegramBotInbox.classify(update, owner, now)`:

- No `message` key → `.ignore(<first other key sorted>)` (e.g. `edited_message`, `channel_post`, `callback_query`).
  Edits are never run.
- No `chat.id` → ignore "no chat". `chat.type != "private"` → group path (below).
- Private: require `from` present, `!from.is_bot`, `from.id == chat.id`, no `sender_chat`; else ignore "not a person's
  own private chat". Automated (`sender_business_bot` present, or `is_from_offline` present and not false) → ignore
  "a business bot's or away message" (a business bot can't pair either).
- `isOwner = owner.userId == from.id && owner.chatId == chat.id`. Forwarded = any of `forward_origin, forward_from,
  forward_from_chat, forward_sender_name, forward_date, forward_signature, is_automatic_forward`; via-bot = `via_bot`.
- Not owner: forwarded/via-bot → ignore ("forwarded message from a stranger" / "via-bot message from a stranger") — a
  forwarded `/pair` is not a pairing; `/pair|/start <arg>` while unpaired → `.pair`; else `.stranger(user, chat)`.
- Owner: forwarded → notice "Forwarded messages aren't run, because someone else wrote them. Type the request
  yourself."; via-bot → "Messages sent through other bots aren't run. Type the request yourself."; `now − date > 600 s`
  → "This message arrived while Dictator was offline, so it wasn't run. Send it again if you still need it."; no
  `text` key and media parse succeeds → `.ownerMedia`; empty/whitespace text or unknown kind (game, photo with no
  file…) → "This kind of message can't go to Dictator. Send text, a voice message, a photo, a file, a location or a
  contact."; `/stop` → stop; `/start`, `/help` → "Dictator is listening. Send a message and the agent on your Mac
  answers here. /stop stops the current answer."; `/pair` → "This bot is already paired with you."; anything else
  (including `/goal …`) → `.owner(text)` verbatim.
- Command parsing: text starts with `/`; split once on space/newline; name = head before `@`, lowercased; argument =
  rest trimmed.
- Group/supergroup: only messages with non-zero `ephemeral_message_id` (owner's ephemeral command); everything else
  `.ignore("<type> chat")` — channels too. Then: sender person (not bot, no sender_chat, not automated) else ignore;
  sender ≠ owner (or unpaired) → `.stranger`; older than **60 s** → ignore (too late); forwarded/via-bot → ignore;
  no text → ignore; `/x` with unknown kind → ignore "an unknown group command"; plain text = `ask`. Thread id kept
  only when `chat.is_forum`.

Strangers get **nothing**: no message, no typing, no callback answer (except the guest-button case), no inline result,
no download. Journal: "ignored a message from Telegram user N without answering; more from them in the next 10
minutes isn't logged" — once per user per 600 s (`TelegramBotRefusals`: map user→last date, capacity 500; when full,
prune expired; still full → don't log). `.ignore(reason)` is journaled once per reason per 10 min.

## 7. An owner turn (`runTurn`) and the agent bridge

Effects are performed in order after each poll. `.run` → enqueued on the serial `turns` queue (one turn at a time,
messages queue up FIFO). `.send` → sent inline. `.stop` → `stopTurn()`.

`runTurn(incoming)`:
1. Stale → skip. No agent (`ask == nil`) → "Dictator can't take messages right now.".
2. `beginTurn` (turnRunning = true, clears per-turn confirmation notes), notify UI (busy).
3. Typing: `sendChatAction(typing)` immediately and every **4.5 s** while current.
4. `prepare` (section 12) → problems sent first as `"⚠️ " + problems.joined("\n")` (split).
5. Stream = `TelegramBotReplyStream(thinking: true, rich: true)`. `beginTurn(asking: chat)` marks the upcoming chat so
   `/stop` can cancel a request that hasn't reached the agent yet.
6. Tick timer every **0.3 s** on the replies queue: `stream.pump()` + `haltIfStale` (if the bot was stopped/unpaired/
   token changed while running → `stopTurn()` once).
7. `ask(request, onEvent)` (blocking): `.delta(t)` → `stream.append`, `.activity(step)` → `stream.note`, `.tool` ignored
   here. First event clears "upcoming".
8. End: cancel timers, `endTurn`. Not current → `stream.drop()` (nothing more is written). Success → `stream.finish
   (reply)`; failure → `stream.stop(note)` where note = redacted message; `"Stopped."` → `"⏹ Stopped."`; messages
   starting with `⏳` kept; else `"⚠️ " + message`.

Agent bridge (`TelegramBotTurn`), in-process HTTP `POST /v1/message`, wait up to **900 s**:
request `{"chat": "-268268", "text", "stream": true, "title": "Telegram bot", "temporary"?: true, "own"?: <owner's own
words>, "files"?: [{"name","mime_type","data": base64}], "files_from"?: "others", "audio"?: base64, "languages"?: [..]}`.
Response NDJSON, read incrementally (lines can split across chunks; UTF-8 safe): `{"turn":id}`, `{"delta":"…"}`,
`{"progress":{"type":"tool","tool","status","label","emoji"}}` → activity line `emoji + " " + label` (label falls back
to the bare tool name with `_`→space; `status:"completed"` lines yield nothing) and the tool name is reported as
`.tool`; `{"progress":{"type":"status","text"}}` → activity text. Outcome: HTTP ≠ 200 → last line's `error` or "Dictator
couldn't take the message (HTTP n)."; else scan lines from the end: `reply` → success, `error` → failure, `stopped:true`
→ "Stopped."; none → "⏳ This is taking a while. The answer will come here when it's ready." (also on socket
timeout/exception; the late answer is delivered later through `deliver`).

Bot chats: `-268268` (owner DM), `-268269` (inline), single-use `-26827` + 13 random digits (18 chars) for guest
commands. `isBotChat(key)`. Anything the agent/background tasks send to a bot chat (`tasks.divert`,
`divertDelivery`, `botDelivery`) is routed to `deliver(text)` / `deliver(params)` → owner DM, never to the Telegram
desktop app. Dropped (journal) if the bot is off or unpaired.

## 8. Streaming answers (`TelegramBotReplyStream`)

Constants: `firstDelay 0.6 s`, `firstLength 40` chars, `editInterval 1.2 s`, `tick 0.3 s`, `retries 2`,
`longestWait 30 s`, `draftRefresh 20 s`, limit `TelegramBotReply.limit = 4000` UTF-16 units (margin under 4096).
State: `pending` (raw markdown not yet sealed), `messages[] {id, source(markdown or nil for thinking), shown}`,
`sealed` (index of first unsealed message; `live` = last message if unsealed), `firstText`, `lastWrite`, `holdUntil`,
`phase ∈ streaming|halted|done`.

- `append(delta)`: ignored when done/empty; `firstText` = time of first non-whitespace delta; `pump()`.
- `pump()` (also every tick): only while `streaming`; inside `holdUntil` (429) → return.
  `body` = pending minus leading whitespace; `text` = trimmed body.
  `early` = (no message has a `source`) ∧ `text.count < 40` ∧ (`firstText` nil or < 0.6 s ago).
  Thinking mode and (`text` empty or early) → `think()` (section 11), return.
  `lastWrite` < 1.2 s ago → return.
  If `TelegramBotMarkdown.cut(body, limit)` yields `(head, rest)` (body longer than the limit): if `live.source !=
  head` show(head) (failure → return); seal it; `pending = rest`; if nothing was written, pump again at once.
  Else if text non-empty ∧ ≠ `live.source` ∧ not early → `show(text)`.
  ⇒ The first message goes out as soon as there are ≥40 chars, or 0.6 s after the first letter; edits at most every
  1.2 s and only when the text changed; whitespace alone never sends; overflow seals the message at a split point
  and continues in a new one (one write per interval).
- `show(markdown)`: render to entities; if rendered > limit take the first split part; edit `live` or `sendMessage`;
  `lastWrite = now` even on failure. Failure: 429 → `holdUntil = now + retry_after`; `.refused`/`.unauthorized` →
  `halted` (no more streaming edits; the final answer still arrives, as new messages if needed). "Not modified" = ok.
- `finish(reply)`: if `rich` and `wantsRich(reply)` and `richMarkdown(reply)` exists → `sendRichMessage(markdown)`
  (retrying 429) and on success delete every streamed message, done. Otherwise `parts = render(trim(reply)).split(limit)`
  (empty → "(no reply)") → `settle(parts)`.
- `settle(parts)`: phase=done; if `holdUntil` in the future sleep `min(remaining, 30)`; for each index shared by
  parts and messages edit only if `shown != part` (retrying: on 429 sleep `min(retry_after, 30)`, up to 2 retries); an
  edit failure stops the edit pass; delete leftover streamed messages the final answer doesn't need; send remaining
  parts as new messages. The final text replaces what streamed; if it already shows, nothing is written.
- `stop(note)`: keep sealed answer messages, then `render(pending) + "\n\n" + note` split → `settle`. A thinking-only
  message becomes just the note ("⏹ Stopped.").
- `drop()`: done, nothing more is written. Every write first checks `allowed()` (= still current owner/generation);
  false → done.
- No final failure with nothing streamed → single "⚠️ <error>" message.

`TelegramBotSingleReply` (ephemeral and inline surfaces, one message only): starts with the placeholder already shown
(`Thinking…`, lastWrite = now). `pump` (if `streams`): every ≥1.2 s, show thinking steps while early, else
`clipped(text)` = Markdown.cut at `limit − 2` + " …". `finish(reply, markup)`: empty → "(no reply)"; if rendered >
limit or `wantsRich` → try `rich` edit (`rich_message.markdown`); fits → final edit with markup (failure → `undelivered`);
too long → clipped + `"\n\nThe full answer is in the bot chat."` and `overflow(full)` sends the full text to the owner
DM. `replace(line)`, `finishPlain(text)` (safe guest formatting), `stop(note)`. `streams=false` for inline/guest
publications (no partial public text).

## 9. Splitting (exact)

`TelegramBotReply.cut(text, limit)` (on Characters = grapheme clusters, measured in UTF-16): if `utf16 ≤ limit` →
nil. Window = longest prefix of whole characters with utf16 ≤ limit (at least 1 char). Break point = the last of
`"\n\n"`, then `"\n"`, then `" "` inside the window whose start is ≥ half the window's length; head = text before
it, rest = after it (separator dropped); no qualifying break → hard cut at window end. Head trimmed, rest
left-trimmed. `split` repeats; empty parts dropped. 9000×"x" → [4000, 4000, 1000]; emoji never cut in half.

`TelegramBotFormatted.split(limit)` does the same on rendered text and **slices entities**: each entity is clipped to
the slice and re-based; zero-length dropped; parts trimmed (entities adjusted). So a code block continues as `pre`
(with its language) in the next part, a bold span continues bold.

`TelegramBotMarkdown.cut(source, limit)` (streaming on raw markdown): Reply.cut; if the head leaves a fence open,
cut again at `limit − len(marker) − 1`, append `"\n" + marker` to the head and prepend `marker + language + "\n"` to the
rest, so both halves render as code with the language.

## 10. Markdown → Telegram entities (no HTML, no parse_mode)

`render(source)` → `(text, entities[])` with **UTF-16 offsets/lengths**. `\r\n` → `\n`. Blocks are joined with a
single `\n` (blank lines are kept as empty paragraphs). Block rules, first match wins:
- Fence: ≤3 leading spaces, ≥3 of `` ` `` or `~` (backtick info may not contain a backtick); language = first word
  filtered to `[A-Za-z0-9+#._-]`, ≤32 chars. Body until a line that is only ≥ same count of the marker (or EOF →
  unclosed fences still render as `pre`). Body verbatim → one `pre` entity with `language`.
- Table: line contains `|`, next line is a delimiter (cells only `:?-+:?`, needs a `-`). Rows continue while lines
  contain `|`. Cells: strip one leading/trailing `|` (not `\|`), `\x` escapes, trim. Cell text = inline-rendered
  **plain** text (formatting dropped). Columns padded to max width (character count), joined with `" | "`, trailing
  spaces stripped; separator line = `-`×width joined by `"-+-"`. Whole table = one `pre` (no language).
  `| Name | Qty |…` → `"Name  | Qty\n------+----\napple | 3\nkiwi  | 12"`.
- Quote: lines `>` (≤3 spaces before, optional one space after). Consecutive lines joined by `\n`, each inline-
  rendered; entity `blockquote`, or `expandable_blockquote` if > 6 lines or > 700 UTF-16 units.
- Paragraph line: heading `#`…`######` + space (closing `#`s removed) → inline + `bold`; rule (≥3 of `-`,`*`,`_` with
  spaces) → `"———"`; bullet `- * +` + space → indent + `•` (or `☐` for `[ ] `, `☑` for `[x] `/`[X] `) + space + inline;
  ordered `\d{1,9}[.)] ` → indent + `N. ` + inline; else inline.

Inline scanner (left to right):
- `\` + ASCII punctuation/symbol → that char literally.
- Backtick run of n: matching run of exactly n later → `code` (strip one space each side if both present and content
  isn't all spaces); otherwise literal backticks.
- `![label](url)` → label (or url if empty) as `text_link`; `[label](url)` → inline(label) as `text_link`. Brackets
  nest, `\` skips, parentheses inside the URL are balanced (`https://example.com/a_(b)` works); target = first word,
  `<…>` stripped. URL must be `http://`, `https://` or `mailto:` (case-insensitive), ≤2048 chars, parseable; otherwise
  the whole thing stays literal (`[bad](javascript:alert(1))`).
- `<https://…>` autolink without spaces → the URL as plain text (Telegram auto-links it).
- Emphasis delimiters tried in order `***`,`___` (bold+italic), `**`,`__` (bold), `~~` (strike), `*`,`_` (italic).
  Opens if: matches, next char exists, isn't whitespace or the delimiter char; for `_` the previous char isn't a
  letter/digit (snake_case stays); previous char isn't the delimiter char. Closing: search from open+len+1, skipping
  code spans; previous char not whitespace/delimiter; next char not the delimiter char; for `_` next char not
  letter/digit. Inner text rendered recursively. Unclosed → literal.
- `normalized`: drop zero-length; drop `code` inside a `text_link`; **split emphasis around code** (`**run `make`
  now**` → bold "run ", code "make", bold " now"); sort by offset, longer first.
Results from tests: `"**bold _inner_ end**~~gone~~***both*** a*b*c snake_case_name 2 * 3 * 4"` →
`"bold inner endgoneboth abc snake_case_name 2 * 3 * 4"`, bold [bold inner end, both], italic [inner, both, b],
strike [gone]. Every streaming prefix must render valid entities (in-range, properly nested, nothing inside code).

Rich messages: `wantsRich(src)` = has a table, or (has any structured line — heading, fence, quote, bullet — **and**
the rendered text would split into >1 part). `richMarkdown(src)`: ≤400 lines, ≤30000 UTF-8 bytes, outside code
(fences and backtick spans) `<` → `&lt;` and `![` → `[` (images become links); trimmed. Sent as
`sendRichMessage {chat_id, rich_message: {markdown}}`. Refused → falls back to entity messages.

## 11. Thinking display

`TelegramBotThinking`: `shownSteps 6`, `richSteps 3`; titles "Thinking…" (message) and "Thinking" (drafts — Telegram
animates its own dots; tests forbid `…` in drafts and any doubled ellipsis). Draft mode starts `rich`:
- rich draft: `sendRichMessageDraft {chat_id, draft_id, rich_message: {blocks: [{"type":"thinking","text": last 3
  steps joined "\n" or "Thinking"}]}}`; plain draft: `sendMessageDraft {chat_id, draft_id, text, entities}` with italic
  title + `\n` + blockquote of last 6 steps (expandable if > 3). `draft_id` random in 1…2^31−1, fixed per stream.
- Cadence: not again within 1.2 s after a step change, nor within 20 s if steps unchanged (refresh before Telegram's
  30 s expiry). 429 → next draft after retry_after. network/server/conflict/cancelled → keep the mode, retry later.
  Any other error (e.g. 404 method not found, "available only for private chats") → degrade rich→plain→off at once
  (same pump) and never try the better mode again.
- `off`: a real message "Thinking…" + steps quote (source = nil), edited ≤ every 1.2 s, and later **edited into the
  answer** (stays one message).
- `note(step)`: newlines → spaces, trim, skip if equal to the last step, cap 120 chars, keep last 6. Drafts stop once
  answer text shows.

## 12. Media in

`TelegramBotMedia.parse(message, caption)` (only for owner messages without `text`); `languages = [from.language_code]`;
`album = media_group_id`. Attachments `{kind, fileId, name, mimeType, size?}`:
- photo: largest by width×height (or file_size) → `photo.jpg`, `image/jpeg` (fixed); animation (preferred over its
  duplicate `document`) → file_name or `animation.mp4`/`video/mp4`; else document → file_name or `file`/octet-stream;
  video → `video.mp4`; video_note → `video-note.mp4` (fixed); audio → `audio.m4a` (mime audio/mp4|x-m4a) else
  `audio.mp3`, + note `[Audio file: Performer – Title, m:ss]`; voice → `incoming.voice` (`voice.ogg`, `audio/ogg`) sent
  as `audio` for transcription; sticker → `sticker.tgs`/`.webm`/`.webp` + note `[A sticker 😂 from the set “X”]`.
- venue → `[A shared place: Title, Address — lat, lon https://maps.apple.com/?ll=…]` (location of a venue not
  repeated); location → `[A shared [live ]location: 55.75580, 37.61730 https://maps.apple.com/?ll=… (±25 m)]`
  (Windows port: use a neutral maps URL, e.g. `https://www.openstreetmap.org/?mlat=&mlon=`); contact → `[A shared
  contact: First Last, +phone\nvCard:\n<first 1500 chars>]`; poll → `[A shared poll|quiz[, anonymous][, several answers
  allowed][, closed]: Question\n- Opt (n)…]`; dice → `[Sent 🎲, it landed on 4]`.
- Given file names sanitized (`UploadStore.fileName`: last path component, `/`→`_`, no newlines/NUL, ≤120 chars, empty
  or leading `.` → prefixed `file`). Nothing parsed → nil → "unsupported" notice.

Albums: an owner media message with `media_group_id` opens/extends the pending album (`merge`: captions joined by
`\n\n`, notes and files appended, first voice, first languages). It is flushed (one turn) when: 0.8 s pass without a
new part (poll timeout drops to 1 s while open), a different album starts, or any other owner message arrives (album
keeps its place before it). Stranger messages, ignored updates, callbacks, inline and guest updates never split it.
Stop/start drops it.

`prepare(incoming)`: plain text → request `{text}`. Otherwise `text = [caption] + notes` joined `\n\n` (non-empty),
`own = caption` (only the caption counts as the owner's own words), `languages = candidates(owner, mac)`.
Budget `room = 40 MB` (`UploadStore.maximumBytes`), max **10 files** per message, per-file cap **20 MB**
(`downloadLimit`). Voice first, then files in order. `fetch`: limit = min(20 MB, room); known `size > limit` → refuse
before `getFile`; `getFile` (→ path, size; size > limit → refuse); `download(limit)` (in memory). Messages:
- over 20 MB: "“name” is 25.0 MB, over the 20 MB a bot can download. Send it to Dictator in Telegram on the Mac
  instead." (size omitted if unknown; voice is "The voice message").
- fits 20 MB but not the remaining 40 MB room: "“name” wasn't passed on: one message takes up to 40 MB of files."
- 11th file: "“name” wasn't passed on: one message takes up to 10 files."; other errors: "Couldn't download “x”: …".
Problems are sent to the owner (`⚠️ …`). If files/voice were wanted and **none** arrived → no turn. Else skipped
names are appended to the agent text: `[These attachments couldn't be downloaded from Telegram and are missing: “a”,
“b”. The user was told.]`.

Voice languages (`candidates(owner, mac)`): codes = first subtag, 2–3 ASCII letters, lowercased, aliases
`nb→no, iw→he, fil→tl, jv→jw`; Mac languages (preferred + keyboard layouts) first, deduped; if none known → `[]` (no
forced language); then add the owner's Telegram language. `["en"], ["ru-RU","en-US","ru"]` → `["ru","en"]`.
Windows: use `GetUserPreferredUILanguages` + installed keyboard layouts.

## 13. Media out (`deliver(params)`, `TelegramBotOutgoing.plan`)

`params = {"chat","text","file"?: {"name","mime","data": base64, "voice"?: {"duration","waveform"}}, "widget"?: {…}}`.
- widget → one text: `"🧩 <caption or “name” or 'A widget'>\n\nThis is an interactive widget; only Telegram on the Mac
  can show it."` (Windows: reword).
- no file → caption as text (if any). Broken base64 → nothing (journal).
- Method by mime (lowercased): voice dict → `sendVoice`/`voice` (+ `duration`); `image/jpeg|jpg|png` → `sendPhoto`
  if ≤ **10 MB** else `sendDocument`; `image/gif` → `sendAnimation`; `audio/mpeg|mp3|mp4|x-m4a|m4a` → `sendAudio`;
  `video/mp4` → `sendVideo` + `supports_streaming=true`; anything else (wav, quicktime, pdf…) → `sendDocument`.
- Fields: `chat_id`, optional `duration`, `supports_streaming`, `caption` only if non-empty and ≤ **1024** UTF-16;
  a longer caption is sent **after** the file as text messages. No parse_mode.
- Multipart body exact: per field `--B\r\nContent-Disposition: form-data; name="n"\r\n\r\nvalue\r\n`; file part
  `--B\r\nContent-Disposition: form-data; name="photo"; filename="…"\r\nContent-Type: <type>\r\n\r\n<bytes>\r\n--B--\r\n`.
  Names/filenames: `"`, `\`, control chars, DEL, U+2028/2029 → `_`. Content-Type must match
  `[A-Za-z0-9!#$&^_.+-/]{1,100}` with exactly one `/`, else `application/octet-stream` (no header injection).
  Boundary `dictator-<UUID>`.
- Upload loop: 429 → sleep `min(retry_after, 30)` up to 2 times; `.refused` with a non-document method → resend as
  `sendDocument` (field `document`, keep only chat_id+caption), e.g. `PHOTO_INVALID_DIMENSIONS`; other errors →
  journal. Text sends: same 429 retry (×2), then give up with a journal line.

## 14. Confirmations ✅ / ✖️

Remote-answerable kinds (`remoteKinds`): `send_message`, `edit_message`, `send_file` (Telegram sends/edits as the
user, arriving via `POST /v1/confirm`), `gmail-send`, `macfile` (giving the agent a file from the Mac). Everything
else — deleting, money (`send_stars`), Lockdown asks, `auto-approve`, `vm-internet`, `claude-code`, `mcp:*`,
`macrender`/Blender, scripts, Accessibility — and every "Always" answer is Mac-only. For those, while a bot turn runs,
`noteConfirmation(title)` sends once per title per turn: "⏸ Dictator is asking on your Mac: “<title≤200>”. Confirm
or decline it there; nothing is approved from Telegram."

`ask(ask, timeout = 170 s, onAnswer, onUnposted)` returns a handle or nil. nil unless: kind remote-allowed ∧ a bot turn
is running ∧ it is not a single-use (guest command) chat ∧ running ∧ paired ∧ (not Lockdown — checked by the caller).
Registers `asks[token]` (token = 16 CSPRNG bytes hex = 32 chars; expired entries pruned after `expires + 600 s`),
then (outbox) posts:
- text: `"🔐 " + bold(title≤200)` + (`"\n" + quote(text≤3000)`, expandable if > 600 chars) + `"\n\n" + "Answer here or on
  the Mac; the first answer counts."`
- keyboard one row: `{"text": "✅ " + (action or "Allow")≤40, "callback_data": "y:<token>", "style": "success"}`,
  `{"text": "✖️ Cancel", "callback_data": "n:<token>", "style": "danger"}` (callback data 34 bytes).
Posting fails → entry removed, `onUnposted()` (caller falls back to the Mac immediately). If settled before the post
returned, the outcome is shown at once.

Callback handling (`answer`): data parsed strictly `^[yn]:[0-9a-f]{32}$`. Conditions: from == owner ∧ chat == owner chat
∧ token known ∧ not settled ∧ not being answered ∧ posted ∧ `callback.message == posted id` ∧ before expiry.
Stranger → silence. Owner but invalid/stale/other message → `answerCallbackQuery("This request isn't waiting any
more.")`. Valid → `onAnswer(approve)` (returns false if the Mac already won → "isn't waiting" toast); counted →
`answerCallbackQuery(no text)`, outcome `approvedHere`/`declinedHere`, edit the question: same body with the last line
replaced by the outcome and `reply_markup = {"inline_keyboard": []}` (buttons gone). Outcome lines: "✅ Approved here.",
"✖️ Declined here.", "✅ Approved on the Mac.", "✖️ Declined on the Mac.", "⌛ No answer in time; nothing was done.".
Precedence (`yields`): a Mac outcome is final; any other outcome can be replaced by a different one (an expiry can be
corrected by a later Mac answer; a phone answer the app didn't take is corrected to the Mac's answer).

`TelegramBotConfirmDesk` (served at `POST /v1/confirm` and `/v1/confirm/resolve` for the Telegram app):
- `confirm({id, kind, title, text?, action?, lifetime?, resume?, lockdown?})`: id 8–64 `[A-Za-z0-9-]`, kind, non-empty
  title else 400. `lockdown:true` → `{"answer":"none"}`. `wait = clamp(timeout, 1, 170)`; `lifetime = clamp(0, 12 h)`;
  if `lifetime > wait` the entry lives until `now + lifetime` (the bot buttons stay up to **12 h**).
  An early Mac answer for this id (resolve before confirm) → `"mac"` without ever posting. Duplicate live id → 409.
  Otherwise ask the runner; nil handle → `"none"` (app shows its own alert). Wait `wait` seconds: answered →
  `"approved"|"declined"|"mac"|"none"`; timeout with a lifetime still running → `{"answer":"waiting"}` (entry kept,
  `polling=false`); else `"expired"` (handle.expired → question shows ⌛).
- `resume:true` with same id: if still waiting and not being polled → wait again (a tap made in between is returned);
  already finished → its stored answer (kept 170+600 s). Never posts twice.
- `resolve({id, approved, outcome?})`: Mac answered (`outcome:"expired"` = Mac card timed out). Waiting → report to the
  bot question, claim first answer → `"mac"`. Finished with handle → correct the bot question. Unknown → remember as
  early (≤256 entries, oldest evicted, 170 s). Lapsed waiting entries are swept and expired on each call.
- Mac-side (`HarnessController.ask`): shows the panel and asks the bot in parallel; `TelegramBotFirstAnswer` claim
  decides; overall timeout 170 s → deny + `handle.expired()`.

## 15. `/stop`, halting and revocation

- `/stop` → `stopTurn()`: cancel (drop queued + the not-yet-started "upcoming" request) on `-268268`, `-268269`, the
  active single-use chat and the upcoming chat; the agent answers "Stopped." → text so far + "\n\n⏹ Stopped.". Switch
  off, unpair, new token or Remove halt a running turn **once** (`halted` flag; tick-based `haltIfStale`).
- Revoke: owner nil; album/asks/answers/holds/questions/commands cleared; pairing cancelled; turn stopped; unsettled
  questions → `onUnposted()` at once; posted ones edited **through the old token** to ⌛ without buttons; later deltas,
  queued messages and requests not yet at the agent are dropped/cancelled.

## 16. Group ephemeral commands (`/ask`, `/tldr`, `/draft`)

Owner sends the command (any ephemeral text = `ask`) in a group with the bot.
1. Synchronously in the poll batch, before other work: `sendMessage {chat_id, reply_parameters: {ephemeral_message_id},
   ephemeral_message_parameters: {receiver_user_id: owner}, message_thread_id?, italic "Thinking…"}` (10 s) → returned
   `ephemeral_message_id` is the placeholder; failure → the command doesn't run.
2. `runSingle` on surface `editEphemeralMessageText {chat_id, receiver_user_id, ephemeral_message_id, text+entities |
   rich_message}` (§8 SingleReply); overflow → full answer to the DM.
3. Framed prompt per kind; the group **title never enters the prompt**. Group id → agent peer id (`agentChat`): `id>0`
   ns 0; `< −10^12` ns 2 with `−id − 10^12`; else ns 1 with `−id`; id in (0, 2^52); `((id>>32)<<35) | (ns<<32) |
   (id & 0xffffffff)`: `-1001234567890` → `(2<<32)|1234567890`, `-4567` → `(1<<32)|4567`.
4. Final answer gets buttons: `📤 Send to chat` (`a:s:<token>`) and `📌 Save to bot chat` (`a:k:<token>`); kept answers
   ≤64, 1 h. Send → toast "Sending. If Dictator asks, confirm in the bot chat or on your Mac.", button "⏳ Sending…",
   the exact text is sent to the group **as the user** via the Telegram-app broker (`send_message`, still confirmed,
   refused in Lockdown) → "✓ Sent" or DM "The answer wasn't sent to the group: …" and the button returns. Save → DM
   "📌 From “<group title>”:\n\n<answer>", toast "Saved in the bot chat.", button "✓ Saved". `a:-` = no-op done mark.
   Stale → "This answer is no longer available. Ask again.". Buttons edited with `editEphemeralMessageReplyMarkup`.

## 17. Inline mode

Inline query from the owner (others ignored, throttled journal + security log with ≤300-char preview) →
`answerInlineQuery {results, cache_time: 0, is_personal: true}` with one article: id = `"<unix issued>-<token32>"`,
title "Ask Dictator", description = query≤200, content = italic "Thinking…" placeholder, keyboard `⏳ @bot` URL button.
Empty query → no results. `chosen_inline_result` (needs inline feedback in BotFather; seeing one sets
`inlineFeedback=true`) from the owner, result id issued by this bot within [−60 s, +600 s], with `inline_message_id` →
run in `-268269`, `temporary` + `fresh` (no history/memory), prompt prefixed "[Asked inline. Your answer is published
as the user's own message … must not contain anything private …]". Published only as final text (`streams=false`). If
any non-public tool ran (public = `web_search|web_fetch|web_extract`) or the session read private data → message
replaced by "🔒 The answer went to the bot chat." and the answer goes to the DM with "🔒 Your inline question needed
private data, so the answer wasn't posted in that chat:". Failure → "Dictator couldn't answer this." publicly, detail DM.

## 18. Guest mode (mentions of the bot in any chat) — port last

Owner's `guest_message` (≤600 s old, not relayed, has a question or reply) → placeholder via `answerGuestQuery
{guest_query_id, result: article "Ask Dictator"/Thinking…}` → `inline_message_id`. First answered **without tools** by a
small completion (1200 tokens, 90 s) over material fenced in `<untrusted_messages_<nonce>>` (chat title, replied message
≤3000 chars or its quote, last 50 public messages of that chat, JPEG/PNG images described locally). Replies: plain →
posted with safe formatting (hidden/bidi chars stripped, masked links → "label (url)", `@` → `＠`, only bold/italic/
underline/strike/spoiler/code/pre/quotes); `NEEDS_WEB` + `OPEN:`(≤3 known links)/`SEARCH:` → web step (3 pages × 6000
chars, 6 results, open 2) and answer again; `NEEDS_OWNER:` → the owner's full agent command in a single-use chat
(progress "⏳ Working on it… m:ss · steps: n · <phase>" ≥12 s apart; in-place guard questions `g:i|y|n`). An answer
that read private data is **held** 15 min: "🔐 The answer is ready…" with 👁 Preview `g:v` (paged alerts ≤190 chars
listing links and sources), 📤 Post `g:p`, 🔒 Keep `g:k`; owner-only, that message only. Lines: "This answer wasn't
approved, so it stays private.", "🔒 The owner kept this answer private.", "This one stays unanswered.", "Stopped by the
owner.". Depends on the injection guard (separate study).

## 19. Security log (`telegram-bot-security.log`, next to `telegram-bot.json`)

JSON lines, keys sorted: `{"action":"bot_ignored","chat":"<First Last @user · id N | id N>","date":ISO-8601,
"detail":"<kind>[: <preview>][ (more from them in the next 10 minutes isn't logged)]","outcome":"blocked",
"source":"bot"}`. Kinds: "Message from someone else", "Group command from someone else", "Forwarded message from
someone else", "Pairing attempt with a wrong code", "Pairing attempt while pairing is closed", "Button press from
someone else", "Inline request from someone else". Preview: text/caption with newlines→spaces, > 300 chars → first
300 + "…"; else a media label ("a photo", "a video", "a file", "a voice message", "audio", "a sticker", "a GIF",
"a video message", "a contact", "a location", "a poll") — never content. Throttle per sender per 600 s window: entries
1–4 recorded, 5th recorded with the "more…" suffix, rest skipped; table capacity 500. File created 0600; if appending
would exceed 512 KB keep the last 256 KB starting after a newline. Written on a background queue. Read by the app's
Activity Log viewer (same format as Telegram's own activity log).

## 20. Mini Apps, Telegram Serverless, deploy proxy

One owner-only admin web app per bot on **Telegram Serverless** (`https://app<digits>.tgcloud.ai/`), opened from the
menu button **in the owner's chat only**. The agent (VM) edits only `ui/` and `tables.json` in `~/work/miniapps/admin`
and runs `tgapp` (Node CLI from plugin `telegram-miniapp`); Dictator generates all server code from a template embedded
in `plugins/telegram-miniapp.md` (`cat > "$t/…" <<'TGAPP_EOF'` blocks).
- Template: `web/index.html` (strict CSP; only telegram-web-app.js + `loader.js`); the loader is blank, calls endpoint
  `app`, injects the returned CSS and scripts (blob URLs, in order), then `Admin.start(data)`. Endpoints `app`, `load`,
  `saveProfile`, `saveCommands`, `tableList/Get/Insert/Update/Delete` all `requireOwner`: `initData.user.id == OWNER_ID`
  (number or decimal string) and `auth_date` within 3600 s (+60 s skew; MINIAPPS.md says "a day"); owner 0 refuses all.
- `tables.json`: `{"tables": {t: {"columns": {c: {type, max?, min?, required?}}}}}`, 1–20 tables × 1–30 columns,
  names `^[a-z][a-z0-9_]{0,31}$` (no `sqlite_*`, no `id`/`updated_at`), text max 1–20000 (default 1000), integer/real
  min ≤ max (safe ints), boolean bare; strict JSON. Generates `schema.js`, `lib/spec.js` (`export const SPEC = …;`),
  page `lib/ui.js` (`export const UI = {"css","scripts"(1–64)};` ≤ 1 MB), `lib/owner.js` (`OWNER_ID`).
- `TGCLOUD_TOKEN` (`app<id>:<secret>`) never leaves the host; VM egress to `cloud.telegram.org`/`*.tgcloud.ai` blocked.
- **ServerlessDeployProxy** (VM sees `http://127.0.0.1:8080/harness/tgcloud`) → `https://cloud.telegram.org/<app>/manage
  <path>` with `Authorization: Bearer`. Allowed: `GET /capabilities`, `GET …/get|migrate`, `POST …/static/prepare`,
  `PUT …/static/blob/<sha256>?bundle=`, `POST …/migrate`, `POST …/deploy`; all else 403. Refusal envelope `{"ok":false,
  "error_code","error_type":"DICTATOR_REFUSED","description"}`. Checks: token stored (409), app == token's app (403),
  bot paired privately (409), strict JSON; prepare = only Dictator's `index.html`+`loader.js` (sha256+size) and config
  `{"spa": false}`; blobs only those hashes for a bundle prepared < 1 h; migrate only `dry_run:true` or `apply` of
  upstream `status:"good"` ids; deploy needs consent (409), keys ⊆ {manifest, changed_sources, static,
  expected_revision}, regenerates every module from spec+ui and demands **byte-for-byte equality** (ui exempt), no
  extra/missing modules, secret scan (vault values, both tokens, ghp_/github_pat_/sk-/xox?-/AKIA/AIza/private key) → 403,
  destructive schema changes → host approval then applied after deploy, tainted conversation → every publish asks.
  Forwarded body rebuilt from what was checked; 3xx never followed; token scrubbed to `[TGCLOUD_TOKEN]` in replies.
  After a deploy, reclaim polling at +1/+3/+8 s.
- Consent file `<root>/miniapp.json` `{"confirmed": {"<botId>:<ownerId>": date}}`.
- Agent tools: `bot_mini_app` (bot, owner id, menu button, polling|webhook, consent, app, deploy_url); `mini_app_files
  (spec_json)`; `set_bot_menu_app(url, text≤32="Open")` (https, no userinfo, port 443, hostname not IP; tgcloud must be
  `app\d{1,20}.tgcloud.ai` = the bot's app, other sites warn they receive the owner's signed sign-in; approval unless
  unchanged; `setChatMenuButton {chat_id: owner, menu_button: {type:"web_app", text, web_app:{url}}}`);
  `reset_bot_menu_app` (`{type:"default"}`); `confirm_serverless_ready` (refuse foreign webhook / unhealthy polling;
  one-time approval; reclaim); `restore_bot_polling` (Serverless+consent+bot on → delete silently, else ask; then
  `pollingVerified` within 15 s). Never the default menu button or Main Mini App; only when `owner.chatId == userId`.

## 21. Constants

| Name | Value |
|---|---|
| bot chat ids | `-268268` DM, `-268269` inline, single-use `-26827` + 13 digits (len 18) |
| poll timeout / HTTP timeout | 25 s / 40 s; 1 s while an album is open |
| allowed_updates | message, callback_query, inline_query, chosen_inline_result, guest_message |
| backoff | base 1 s, cap 60 s, retry_after honoured ≤ 3600 s; 429 default 5 s |
| conflict memory | 3 h |
| pairing | 8 chars, 32-letter alphabet, 600 s, 5 wrong/sender/600 s, 20 wrong burn |
| stale owner message / group command / chosen inline | 600 s / 60 s / −60…+600 s |
| refusal log throttle | 600 s per sender, capacity 500 |
| security log | 5 per sender per 600 s, preview 300, 512 KB → 256 KB |
| typing interval | 4.5 s |
| stream | first 0.6 s or 40 chars, edit ≥ 1.2 s, tick 0.3 s, retries 2, max sleep 30 s |
| message limit | 4000 UTF-16 (Telegram 4096) |
| drafts | refresh 20 s, 6 steps (3 in rich block), step ≤ 120 chars, draft_id 1…2^31−1 |
| quote fold | > 6 lines or > 700 units → expandable |
| rich message | ≤ 400 lines, ≤ 30000 bytes |
| media in | 20 MB/file, 40 MB and 10 files per message, album gap 0.8 s, vCard 1500 |
| media out | caption 1024, photo ≤ 10 MB else document, upload timeout 300 s |
| confirm | 170 s, lifetime ≤ 12 h, keep 600 s, early ≤ 256, token 32 hex, title 200, text 3000, fold > 600, action 40 |
| agent reply wait | 900 s |
| group answers | keep 1 h, ≤ 64 |
| guest | hold 15 min, ask patience 5 s, preview page 190, 8 sources, model 1200 tokens/90 s, history 50, context 3000, links 20, pages 3×6000, search 6/open 2, progress 12 s/60 s, task title 60 |
| Mini App | button text 32, URL 2048, poll accepted 2 s, verify 15 s, prepared/approval 1 h, ui 1 MB, 1–64 scripts, 20 tables × 30 cols, text max 20000/default 1000, initData max age 1 h |

## 22. Python port — recommendation and module plan

**Library: raw `httpx` (async) with a thin hand-written client. Not aiogram, not python-telegram-bot.** Reasons:
(1) the bot calls methods/fields those libraries don't model (`sendRichMessage`, `sendRichMessageDraft`,
`editEphemeralMessageText`, `answerGuestQuery`, `ephemeral_message_parameters`, button `style`, `guest_message`
updates) — with a framework you would bypass it anyway; (2) behaviour depends on exact error mapping (404 "method not
found" vs bad token, "not modified" = success, plain-text fallback on entity errors) and on never sending
`parse_mode`; (3) the poller must persist the offset itself, run exactly one `getUpdates`, cancel it instantly on
stop/token change, and process updates in batch with album/placeholder ordering — framework dispatchers fight this;
(4) the whole API surface used is ~30 methods. Use `asyncio` (one event loop thread), `httpx.AsyncClient(http2=False,
limits=max 4 conns, no cookies)`, `keyring` (Windows Credential Manager) for secrets, `regex` for grapheme clusters
(`\X`) so splitting matches Swift's `Character`. Concurrency mapping: poll task (cancel = `task.cancel()` → `.cancelled`); `turns` = `asyncio.Queue` + one worker;
`outbox` = second queue + worker; `replies` serialization is implicit on one loop (keep stream methods sync-free of
awaits between check and mutate, or guard with an `asyncio.Lock`); tick = task sleeping 0.3 s; generation int +
owner snapshot captured in every task. Long blocking agent calls run as awaited HTTP streams.

Package `dictator_win/telegram_bot/`:
- `api.py` — client (call/upload/download/get_file), `APIError` + `from_response()`, `redact()`, token checks,
  `with_plain_fallback()`, wrappers incl. drafts/rich/ephemeral/inline/guest/menu/webhook. `secrets_store.py` — keyring.
- `machine.py` (state machine + backoff), `pairing.py` (`secrets.randbelow`, `hmac.compare_digest`), `inbox.py`
  (`classify` → dataclass `Inbound`), `refusals.py` (+ `security_log.py`) — all pure, unit-tested first.
- `fmt/` — `formatted.py` (UTF-16 helpers, slice/trim/split, builder), `markdown.py` (render, inline, table, normalize,
  rich_markdown, wants_rich, cut), `split.py` (grapheme clusters measured in UTF-16).
- `stream.py` (ReplyStream, SingleReply, Surface, Thinking), `media.py` (parse, merge, outgoing plan, multipart bytes),
  `confirm.py` (callback parsing, Outcome, ConfirmDesk behind `/v1/confirm`, RemoteAsk, FirstAnswer).
- `runner.py` (settings, generation, poll loop, effects, run_turn, prepare/fetch, deliver, ask), `bridge.py`
  (`/v1/message` NDJSON → events, outcome), `groups.py`, `inline.py`, `guest.py`, `miniapp/` (consent, menu, tools,
  deploy_proxy, template).
Phasing: P1 api, machine, pairing, inbox, runner (text), stream, fmt, security log; P2 media in/out, confirmations +
desk, /stop/revoke; P3 group ephemeral, inline; P4 guest + Mini Apps (need the injection guard and VM proxy). Windows:
`%APPDATA%\Dictator\telegram-bot.json`; log ACL = current user; maps link and widget note reworded; languages from
`GetUserPreferredUILanguages` + keyboard layouts; the host approval UI calls `RemoteAsk.answered_on_host()`.

## 23. Test cases to port (from the Swift tests)

Harness: a `FakeTransport` like Swift's (scripted results per method; `getUpdates` parks until pushed or cancelled;
records calls; message ids from 101; `getFile`/`download` from a `stored` dict honouring `limit`); inject `now()`/`sleep()`.
Rules/API — 1 token plausibility (valid, trimmed; empty, no colon, non-digit id, short secret, spaces, `/../` rejected).
2 redaction (`bot[bot token]/getUpdates`, also inside `.network`). 3 error table (200 ok; 401/404→unauthorized; 404
"method not found"→refused; 409 conflict(desc); 429 retry 17; 502 html→server; 400 refused; transient flags).
4 pairing: dash+lowercase accepted, single use → `noCode`, active at 599 s not 600 s, `expired` then `noCode`, 20 random
codes distinct and in alphabet, `I` invalid. 5 limits: 5 wrong/sender → right code `limited`, other sender pairs; 20
wrong across senders burn (right code `noCode`, `burned`); window expiry; malformed/deep-link args never count.
6 classify: owner text, stranger, owner in other chat, group/supergroup/channel reasons, bot sender, sender_chat,
edited_message/channel_post/callback_query reasons. 7 forwarded (`forward_origin`, `forward_from`) and via-bot → owner
notices, stranger variants ignored, forwarded `/pair` not a pairing, business bot/away message ignored (can't pair).
8 `/pair`, `/start CODE`, `/pair@bot` pair only while unpaired; `/start` alone stranger; owner `/pair` → alreadyPaired.
9 owner `/stop`, `/start`→hello, `/goal x` passes as text, photo w/o file → unsupported, 605 s old → stale, "   ".
10 refusal throttle 600 s/sender, flood beyond capacity stops logging. 11 split: "  short  "→["short"], blank→[],
1500 words intact, 9000 x → [4000,4000,1000], 3000 👍 never halved. 12 backoff 1,2,4,8,16,32,60,60; retry 17→17;
attempt 7+retry 3→60; 100000→3600. 13 machine transitions (§4), incl. "a failed bot doesn't retry on its own".
Runner — 14 nothing without token+switch; token never in settings or journal. 15 getMe retried then polling; refused
token: one getMe, no polling until a new token, then only the new token polls. 16 offset absent first, then max+1 incl.
ignored updates, persisted across restart. 17 one poller through 6 on/off/token flips; off cancels the parked poll.
18 network/server/409 back off and recover without re-validating; conflict in status 3 h; new token clears it.
19 strangers (private, group, `/pair`) get no send; 3 security-log entries with preview + user id. 20 no code shown →
nobody pairs; wrong → failures 1, silence; right display code → owner 42 + one paired reply; then "already paired";
unpair clears. 21 owner turn: typing, busy, noteConfirmation once per title, reply split ["a"×3990, "second part"].
22 unpaired meanwhile → reply dropped, later deltas never sent, queued message skipped, failure → single "⚠️ boom".
23 unpair/new token/remove/switch-off stop the running turn exactly once; unpair before the ask → agent never asked;
unpair before an ephemeral/inline request reaches the agent cancels it. 24 deliver only to owner when running+paired;
files/widgets for bot chats diverted even with the desktop app closed.
Bridge — 25 NDJSON reader over arbitrary chunk splits (Cyrillic/emoji); progress → "🔍 Searching the web",
"Compacting"; tools reported separately; outcome rules (reply / error / stopped / HTTP error / late reply).
Stream — 26 whitespace never sends; "Sure" waits; at 0.65 s "Sure, one sec"; 45 chars go at once; no parse_mode.
27 edits ≥1.2 s apart, only on change, one message. 28 429 edit → silent inside retry_after, then catch-up.
29 "not modified" = success; refused edit → halted, final answer as a new message. 30 overflow at limit 60 seals at the
paragraph break, continues in message 102, identical finish writes nothing, nothing over the limit, word split.
31 final text wins, extra streamed message deleted, blank → "(no reply)". 32 final 429 → sleep 3, retry. 33 stop keeps
text + "\n\n⏹ Stopped.", nothing after done. 34 only closed spans carry entities; entity rejection resent plain (send
and edit). 35 final split keeps entities in range, code reopens with "swift". 36 thinking: rich draft at once with keys
{chat_id, draft_id, rich_message} and text "Thinking"; steps after 1.2 s; last 3 steps; 20 s refresh; 429 respected;
answer ends drafts; no "…" in drafts, no doubled ellipsis. 37 rich draft 404 → plain draft in the same pump (italic,
then italic+blockquote), never rich again; network error keeps rich. 38 both refused → "Thinking…" message edited into
the answer; stop → just the note. 39 table → one sendRichMessage with `&lt;script>`, streamed message deleted; refused
rich → `pre` table message; short answers never rich; wantsRich: long prose no, long bullet report yes, short no.
Format — 40 UTF-16 offsets across Cyrillic/emoji/flags. 41 nested/adjacent spans, bold split around code.
42 heading, bullets, ☐, ordered, link with parens, `javascript:` literal, escapes. 43 fence verbatim + language;
unclosed fence still `pre`. 44 table → single `pre`. 45 short quote blockquote(+bold), 8 lines expandable. 46 split
reopens pre/bold; Markdown.cut closes/reopens the fence with its language. 47 every prefix of a complex answer renders
valid entities. 48 richMarkdown neutralizes `<` and `![` outside code; 35 KB → nil.
Media — 49 every incoming kind (largest photo, document defaults, video, video note, animation once, audio + note, voice,
3 sticker kinds, location, venue once, contact+vCard, poll, dice, album id, language). 50 stranger media → stranger;
game → unsupported; forwarded/stale voice notices. 51 album merge. 52 outgoing method per mime (10 MB photo → document,
voice duration, video `supports_streaming`). 53 long caption → file then text; widget note; bad base64 → nothing.
54 exact multipart bytes; Content-Type injection blocked. 55 photo: getFile only for the largest, caption = text = own,
base64 in JSON. 56 voice → `audio` + languages ["en","ru"]; candidates incl. aliases nb/iw/fil. 57 album across polls
= one turn; next message ends it; broken guest update doesn't split it. 58 25 MB refused before getFile and caption not
run; 21 MB skipped, rest runs, agent and owner told. 59 uploads to owner; PHOTO_INVALID_DIMENSIONS → sendDocument;
unpaired → nothing.
Confirm — 60 buttons "✅ Send"/"✖️ Cancel", one token, 34-byte data; tap → onAnswer(true), outcome edit, empty keyboard,
toast nil; replay → "isn't waiting"; token not journaled. 61 stranger press silent; wrong chat/message/token → toast;
nothing approved. 62 unpair/new token → onUnposted at once, ⌛ edit via the old token, later press is a stranger's.
63 Mac first → "Declined on the Mac", late tap refused; expiry; Mac-only kinds and no-turn → nil; gmail-send allowed.
64 desk: declined via button; resolve → "mac"; lockdown/delete kind → "none"; bad id → 400; early Mac answer never
posted; racing resolve ends on the Mac; phone answer corrected to the Mac's; losing tap never shows; Mac after timeout
corrects and stays final; unpostable → "none" < 2 s; unanswered → "expired". 65 webhook summaries (exact strings §3).
Security log — 66 throttle record×4/recordLast/skip; short previews, media labels; bounded file readable by the Activity
Log. Groups/inline/guest (P3–P4): ephemeral classification (kinds, case, follow-up = ask, stranger, unpaired, ordinary
group, unknown command, 120 s stale, forum thread), chat-id vectors (§16), registrations (6 languages, is_ephemeral),
strict `a:` parsing, inline id freshness, owner-only uncached inline answers, private answers diverted, placeholder
before stranger work, Send/Save flows, guest parsing (mention regex, quote narrowing), hold/approve/expire/keep, no
stranger press. Mini Apps: address rules, owner-chat menu after approval, reset without asking, reclaim only for
Serverless + consent + bot on, conflict notes, consent gate, tainted publish asks once; proxy: spec validation, strict
JSON duplicates, deploy-only for the paired app, byte-for-byte modules, rebuilt bodies, destructive changes ask,
loader-only static, no redirects, token stays on the host. `Tests/MiniAppTemplate/*.test.mjs` run unchanged on Node.
