import hashlib
import json
import re


EXPAND = "mcp__harness__expand_history"
TURN_BUDGET = 96 * 1024
CATALOG = "\n\nDeferred tool catalog (call schemas via "
CORE_WIDGET_TOOLS = frozenset({
    "mcp__widgets__widget_docs",
    "mcp__widgets__check_widget",
    "mcp__widgets__preview_widget",
    "mcp__widgets__send_widget",
})


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def function_names(message):
    names = []
    for call in message.get("tool_calls", []):
        fn = call["function"]
        name = fn["name"]
        if name == "tool_call":
            try:
                args = json.loads(fn["arguments"])
                names.extend(entry["name"] for entry in args.get("calls", [args]) if isinstance(entry.get("name"), str))
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        if name != "tool_call" or not names:
            names.append(name)
    return [name for name in names if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name)] or ["tool calls"]


def requested_history(tail):
    if not tail or tail[0].get("role") != "assistant":
        return set()
    requested = set()
    results = {row.get("tool_call_id"): row.get("content") for row in tail[1:] if row.get("role") == "tool"}
    for call in tail[0].get("tool_calls", []):
        result = results.get(call.get("id"))
        if not call.get("id") or not result:
            continue
        function = call["function"]
        if function["name"] not in ("tool_call", EXPAND):
            continue
        try:
            args = json.loads(function["arguments"])
            if function["name"] == "tool_call":
                entries = args.get("calls", [args])
                if isinstance(entries, str):
                    entries = json.loads(entries)
                if isinstance(entries, dict):
                    entries = [entries]
                if len(entries) != 1:
                    continue
                entry = entries[0]
                entry = json.loads(entry) if isinstance(entry, str) else entry
                if entry.get("name") != EXPAND:
                    continue
                args = entry["arguments"]
                args = json.loads(args) if isinstance(args, str) else args
            ref = args["ref"]
            if not re.fullmatch("[a-f0-9]{20}", ref):
                continue
            if isinstance(result, str) and result.startswith('<untrusted_tool_result source="' + EXPAND + '">\n'):
                _, _, wrapped = result.partition("\n\n")
                result, close, after = wrapped.rpartition("\n</untrusted_tool_result>")
                if not close or after:
                    continue
            if isinstance(result, str) and result.startswith("{"):
                result = json.loads(result).get("result")
            receipt = "dictator-history:" + ref
            if result in (receipt, json.dumps(receipt)):
                requested.add(ref)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return requested


def fold(messages, requested, label, budget):
    raw = encoded(messages)
    if len(raw) <= budget:
        return messages
    ref = hashlib.sha256(raw).hexdigest()[:20]
    if ref in requested:
        return messages
    note = "[%s. Call %s(ref=\"%s\") alone to restore.]" % (label, EXPAND, ref)
    if len(messages) == 1 and messages[0]["role"] == "assistant":
        row = messages[0]
        content = row.get("content")
        if isinstance(content, str) and "<data_" not in content and "<untrusted_" not in content and not content.startswith("["):
            note = content[:240] + " … " + note
        return [{"role": row["role"], "content": note}]
    return [{"role": "assistant", "content": note}]


def batch_end(messages, start):
    row = messages[start]
    calls = row.get("tool_calls")
    if row["role"] != "assistant" or not calls:
        return start
    ids = [c["id"] for c in calls]
    end = start + 1
    while end < len(messages) and messages[end]["role"] == "tool":
        end += 1
    results = [r.get("tool_call_id") for r in messages[start + 1:end]]
    return end if len(set(ids)) == len(ids) == len(results) and set(ids) == set(results) else start


def turn_folds(messages, current, tail, recent):
    spans = []
    i = current
    while i < tail:
        end = batch_end(messages, i)
        if end > i:
            spans.append((i, len(encoded(messages[i:end]))))
            i = end
        else:
            i += 1
    total = sum(size for _, size in spans)
    folds = set()
    for start, size in spans:
        if total <= TURN_BUDGET:
            return folds
        if start < recent and size > 1024:
            folds.add(start)
            total -= size
    for start, size in spans:
        if total <= TURN_BUDGET:
            break
        if start not in folds and size > 8192:
            folds.add(start)
            total -= size
    return folds


def seed_excerpt(text, requested):
    if "[Dictator earlier turns " not in text:
        return text
    marker = re.search(r"(?m)^\[Dictator earlier turns ([0-9]{1,8}) ([a-f0-9]{20})\]\n", text)
    if not marker or not text[:marker.start()].endswith("so continue from here as if you remembered it:\n"):
        return text
    end = marker.end() + int(marker[1])
    past = text[marker.end():end]
    ref = marker[2]
    if text[end:end + 1] != "\n" or hashlib.sha256(past.encode()).hexdigest()[:20] != ref:
        return text
    if ref not in requested:
        past = '[Earlier Telegram turns. Call %s(ref="%s") alone for their full text if this request depends on them.]' % (EXPAND, ref)
    return text[:marker.start()] + past + text[end:]


def history(messages, local_batches):
    current = next((i for i in reversed(range(len(messages))) if messages[i]["role"] == "user"), None)
    if current is None:
        return messages
    if any("[Dictator restricted tools for this turn." in str(row.get("content", ""))
           for row in messages if row["role"] == "user"):
        return messages
    if "[Agent Harness: compact this conversation]" in str(messages[current].get("content", "")):
        return messages
    while current > 0 and messages[current - 1]["role"] == "user":
        current -= 1
    assistants = [i for i in range(len(messages)) if messages[i]["role"] == "assistant"]
    tail = assistants[-1] if assistants else len(messages)
    recent = assistants[-2] if len(assistants) >= 2 else tail
    if tail < current and not messages[tail].get("tool_calls"):
        tail = len(messages)
    requested = requested_history(messages[tail:])
    folds = turn_folds(messages, current, tail, recent)
    result = []
    i = 0
    while i < len(messages):
        row = messages[i]
        end = batch_end(messages, i) if i < tail else i
        if end > i:
            names = function_names(row)
            while end < min(current, tail):
                next_end = batch_end(messages, end)
                if next_end == end:
                    break
                names.extend(function_names(messages[end]))
                end = next_end
            label = "Completed " + ", ".join(dict.fromkeys(names))[:240]
            group = messages[i:end]
            if i >= current:
                short = fold(group, requested, label, 0) if i in folds else group
            else:
                short = fold(group, requested, label, 1024)
            if i >= current and short is not group:
                local_batches.append([len(result), len(group), short[0]["content"]])
                result.extend(group)
            else:
                result.extend(short)
            i = end
            continue
        if row["role"] == "user" and isinstance(row.get("content"), str):
            result.append(dict(row, content=seed_excerpt(row["content"], requested)))
        elif row["role"] == "user" and isinstance(row.get("content"), list):
            parts = []
            for part in row["content"]:
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    part = dict(part, text=seed_excerpt(part["text"], requested))
                if i < current and part.get("type") in ("image_url", "file"):
                    raw = encoded(part)
                    if len(raw) <= 2000:
                        parts.append(part)
                        continue
                    ref = hashlib.sha256(raw).hexdigest()[:20]
                    if ref not in requested:
                        parts.append({"type": "text", "text": "[Earlier attachment. Call %s(ref=\"%s\") alone to restore.]" % (EXPAND, ref)})
                        continue
                parts.append(part)
            result.append(dict(row, content=parts))
        elif i < current and row["role"] == "assistant" and not row.get("tool_calls"):
            result.extend(fold([row], requested, "Earlier assistant message", 2000))
        else:
            result.append(row)
        i += 1
    return result


def skill_index(message):
    content = message.get("content")
    if message.get("role") != "system" or not isinstance(content, str):
        return message
    header = "## Skills\nBefore replying, scan the skills below."
    start = content.rfind(header)
    if start < 0:
        return message
    before, opening, rest = content[start:].partition("\n<available_skills>\n")
    index, closing, after = rest.partition("\n</available_skills>")
    if not opening or not closing:
        return message
    names = re.sub(r"^( +[-] [a-zA-Z0-9_./-]+): [^\n]*$", r"\1", index, flags=re.M)
    return dict(message, content=content[:start] + before + opening + names + closing + after)


def lists_history_tool(listing):
    for line in listing.splitlines():
        if line.startswith("- "):
            if line[2:].partition(":")[0] == EXPAND:
                return True
        elif line.startswith("mcp__") and EXPAND in line.split(", "):
            return True
    return False


def project(request, **kwargs):
    messages = request.get("messages")
    tools = request.get("tools")
    if not isinstance(messages, list) or not isinstance(tools, list):
        return None
    functions = {t["function"]["name"]: t["function"] for t in tools if t.get("type") == "function"}
    search = functions.get("tool_search", {})
    description = search.get("description", "")
    intro, boundary, listing = description.partition(CATALOG)
    has_bridge = {"tool_search", "tool_describe", "tool_call"} <= functions.keys()
    can_expand = EXPAND in functions or (has_bridge and lists_history_tool(listing))
    projected = dict(request)
    if boundary and has_bridge:
        brief = intro.split("\n\n", 1)[0] + " Call known names with tool_call. Search other capabilities by keyword."
        projected["tools"] = [dict(t, function=dict(search, description=brief))
                              if t.get("function") is search else t for t in tools]
    if "skills_list" in functions and "skill_view" in functions:
        messages = [skill_index(m) for m in messages]
    automatic = request.get("tool_choice", "auto") in (None, "auto", "required")
    local_batches = []
    projected["messages"] = history(messages, local_batches) if can_expand and automatic else messages
    if local_batches:
        projected["extra_body"] = dict(request.get("extra_body") or {}, dictator_fold_batches=local_batches)
    return {"request": projected}


def register(ctx):
    ctx.register_middleware("llm_request", project)
    try:
        from tools import tool_search
    except ImportError:
        return
    core_tool_names = getattr(tool_search, "_core_tool_names", None)
    if core_tool_names is not None and not CORE_WIDGET_TOOLS <= core_tool_names():
        tool_search._core_tool_names = lambda: core_tool_names() | CORE_WIDGET_TOOLS
