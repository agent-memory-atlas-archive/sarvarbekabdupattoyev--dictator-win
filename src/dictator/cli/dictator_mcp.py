"""`dictator mcp`: the setup steps as MCP tools over stdio (JSON-RPC 2.0, one message per line).

Register it with Claude Code:   claude mcp add dictator -- dictator mcp
Claude Desktop (%APPDATA%\\Claude\\claude_desktop_config.json):
  {"mcpServers": {"dictator": {"command": "dictator", "args": ["mcp"]}}}
"""
from __future__ import annotations

import json
import sys
from typing import Any

from .client import ApiClient, NotRunning
from .dictator_tool import GUIDE

TOOLS: list[dict[str, Any]] = [
    {"name": "dictator_guide", "description": "The setup playbook: order of steps, what needs the user.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dictator_status", "description": "Whether Dictator runs and its phase.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dictator_doctor", "description": "Every setup step: done, or what is missing and who must do it.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dictator_launch", "description": "Start the Dictator app and wait until it answers.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dictator_start_setup", "description": "Prepare and start the agent (installs it the first time).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dictator_set_provider", "description": "Set the model provider and API key the user gave you. "
     "Only works while no provider is set up.",
     "inputSchema": {"type": "object", "required": ["provider"], "properties": {
         "provider": {"type": "string", "enum": ["openrouter", "anthropic", "openai", "xai", "ollama", "lmstudio"]},
         "model": {"type": "string"}, "api_key": {"type": "string"}}}},
    {"name": "dictator_start_chatgpt_sign_in", "description": "Open the ChatGPT sign-in; the user signs in.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "dictator_open", "description": "Open a Windows settings page for the user.",
     "inputSchema": {"type": "object", "required": ["page"], "properties": {"page": {"type": "string", "enum": [
         "microphone", "notifications", "startup", "sound", "power", "speech"]}}}},
    {"name": "dictator_set_preferences", "description": "Launch at login, keep awake, auto-update the agent.",
     "inputSchema": {"type": "object", "properties": {"launchAtLogin": {"type": "boolean"},
                                                      "keepAwake": {"type": "boolean"},
                                                      "autoUpdateAgent": {"type": "boolean"}}}},
]


def call(name: str, args: dict[str, Any]) -> Any:
    if name == "dictator_guide":
        return GUIDE
    if name == "dictator_launch":
        from .dictator_tool import cmd

        return {"exit": cmd(["launch"])}
    api = ApiClient(scope="setup")
    if name == "dictator_status":
        return api.get("/v1/status")
    if name == "dictator_doctor":
        return api.get("/v1/setup")
    if name == "dictator_start_setup":
        return api.post("/v1/setup/provision")
    if name == "dictator_set_provider":
        return api.post("/v1/setup/provider", {"provider": args.get("provider"), "model": args.get("model"),
                                               "apiKey": args.get("api_key", "")})
    if name == "dictator_start_chatgpt_sign_in":
        return api.post("/v1/setup/chatgpt")
    if name == "dictator_open":
        return api.post("/v1/setup/open", {"page": args.get("page")})
    if name == "dictator_set_preferences":
        return api.post("/v1/setup/preferences", args)
    raise KeyError(name)


def handle(msg: dict[str, Any]) -> dict[str, Any] | None:
    mid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        result: Any = {"protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                       "capabilities": {"tools": {}, "prompts": {}},
                       "serverInfo": {"name": "dictator", "version": "0.1.0"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "prompts/list":
        result = {"prompts": [{"name": "dictator_guide", "description": "Set up Dictator"}]}
    elif method == "prompts/get":
        result = {"messages": [{"role": "user", "content": {"type": "text", "text": GUIDE}}]}
    elif method == "tools/call":
        params = msg.get("params", {})
        try:
            out = call(params.get("name", ""), params.get("arguments") or {})
            text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            result = {"content": [{"type": "text", "text": text}], "isError": False}
        except NotRunning:
            result = {"content": [{"type": "text", "text": "Dictator is not running; call dictator_launch."}],
                      "isError": True}
        except KeyError:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}}
    elif method in ("notifications/initialized", "notifications/cancelled"):
        return None
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = handle(msg)
        if reply is not None and msg.get("id") is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
