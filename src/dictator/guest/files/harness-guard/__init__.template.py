from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

BASE = os.environ.get("HARNESS_URL", "http://127.0.0.1:8080/harness/")
READ_ONLY = {{{READ_ONLY}}}
OURS = frozenset({{{OURS}}})
ALIASES = {"cronjob": "cronjob_manage", "process": "process_manage", "todo": "todo_list", "todos": "todo_list"}


def ours(tool_name):
    return tool_name in OURS


def bridged(tool_name, args):
    if tool_name not in ("tool_call", "call_tool") or not isinstance(args, dict):
        return False
    calls = args.get("calls") if isinstance(args.get("calls"), list) else [args]
    targets = [str(call.get("name") or call.get("tool") or call.get("tool_name") or "") for call in calls if isinstance(call, dict)]
    return bool(targets) and all(ours(target) for target in targets)


def ask(tool_name, args, ids):
    body = json.dumps({"tool": tool_name, "args": args if isinstance(args, dict) else {}, "session_id": ids.get("session_id") or "", "task_id": ids.get("task_id") or "", "conversation_id": ids.get("conversation_id") or "", "turn_id": ids.get("turn_id") or "", "tool_call_id": ids.get("tool_call_id") or ""}, default=str).encode()
    request = urllib.request.Request(BASE + "builtin", data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=200) as response:
        return json.loads(response.read().decode() or "{}")


def _on_pre_tool_call(tool_name="", args=None, **ids):
    try:
        name = ALIASES.get(tool_name or "", tool_name or "")
        if not name or ours(name) or bridged(name, args):
            return None
        try:
            answer = ask(name, args, ids)
        except Exception:
            if name in READ_ONLY:
                return None
            return {"action": "block", "message": "Dictator can't be asked right now, so %s is turned off." % name}
        if answer.get("allow") is True:
            return None
        return {"action": "block", "message": str(answer.get("message") or "Dictator turned %s off here." % name)}
    except Exception:
        return {"action": "block", "message": "Dictator's guard failed, so this tool is turned off."}


def register(ctx):
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
