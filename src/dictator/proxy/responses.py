"""chat/completions <-> Responses API bridge (ResponsesBridge.swift; study 02 §2.6)."""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from typing import Any, ClassVar

TOOL_NAMESPACE = "harness"


def plain_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(p["text"] for p in content if isinstance(p, dict)
                     and p.get("type") in ("text", "input_text", "output_text") and isinstance(p.get("text"), str))


def input_content(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "input_text", "text": content}] if content else []
    out: list[dict[str, Any]] = []
    for part in content if isinstance(content, list) else []:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind in ("text", "input_text") and isinstance(part.get("text"), str):
            out.append({"type": "input_text", "text": part["text"]})
        elif kind == "image_url":
            image = part.get("image_url")
            url = image.get("url") if isinstance(image, dict) else image
            if isinstance(url, str):
                out.append({"type": "input_image", "image_url": url})
        elif kind == "file":
            file = part.get("file") if isinstance(part.get("file"), dict) else {}
            if isinstance(file.get("file_data"), str):
                out.append({"type": "input_file", "filename": file.get("filename") or "file",
                            "file_data": file["file_data"]})
    return out


def cache_key(model: str, instructions: str) -> str:
    return "harness-" + hashlib.sha256(model.encode() + instructions.encode()).digest()[:12].hex()


def chat_effort(chat: dict[str, Any]) -> str | None:
    if isinstance(chat.get("reasoning_effort"), str):
        return chat["reasoning_effort"]
    reasoning = chat.get("reasoning")
    if isinstance(reasoning, dict) and isinstance(reasoning.get("effort"), str):
        return reasoning["effort"]
    return None


def request_from_chat(chat: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, Any]:
    options = options or {}
    instructions: str | None = None
    items: list[dict[str, Any]] = []
    for message in chat.get("messages") or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role") or "user"
        if role == "system":
            text = plain_text(message.get("content"))
            if not text:
                continue
            if instructions is None and not items:
                instructions = text
            else:
                items.append({"type": "message", "role": "system", "content": [{"type": "input_text", "text": text}]})
        elif role == "assistant":
            text = plain_text(message.get("content"))
            if text:
                items.append({"type": "message", "role": "assistant",
                              "content": [{"type": "output_text", "text": text}]})
            for call in message.get("tool_calls") or []:
                function = call.get("function") if isinstance(call, dict) and isinstance(call.get("function"), dict) else {}
                items.append({"type": "function_call", "call_id": call.get("id") or "", "name": function.get("name") or "",
                              "namespace": TOOL_NAMESPACE, "arguments": function.get("arguments") or "{}"})
        elif role in ("tool", "function"):
            items.append({"type": "function_call_output", "call_id": message.get("tool_call_id") or "",
                          "output": plain_text(message.get("content"))})
        else:
            content = input_content(message.get("content"))
            if content:
                items.append({"type": "message", "role": "developer" if role == "developer" else "user",
                              "content": content})
    model = chat.get("model") if isinstance(chat.get("model"), str) else ""
    request: dict[str, Any] = {"model": model, "input": items, "store": False, "stream": True}
    if instructions is not None:
        request["instructions"] = instructions
    request["prompt_cache_key"] = chat["prompt_cache_key"] if isinstance(chat.get("prompt_cache_key"), str) \
        else cache_key(model, instructions or "")
    functions = []
    for tool in chat.get("tools") or []:
        function = tool.get("function") if isinstance(tool, dict) else None
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            continue
        converted: dict[str, Any] = {"type": "function", "name": function["name"],
                                     "parameters": function.get("parameters") or {"type": "object", "properties": {}}}
        if isinstance(function.get("description"), str):
            converted["description"] = function["description"]
        if isinstance(function.get("strict"), bool):
            converted["strict"] = function["strict"]
        functions.append(converted)
    functions.sort(key=lambda f: f["name"])
    if functions:
        request["tools"] = [{"type": "namespace", "name": TOOL_NAMESPACE, "description": "Tools of this agent.",
                             "tools": functions}]
        choice = chat.get("tool_choice")
        if isinstance(choice, str):
            request["tool_choice"] = choice
        elif isinstance(choice, dict) and isinstance(choice.get("function"), dict) and choice["function"].get("name"):
            request["tool_choice"] = {"type": "function", "name": choice["function"]["name"]}
        if isinstance(chat.get("parallel_tool_calls"), bool):
            request["parallel_tool_calls"] = chat["parallel_tool_calls"]
    effort = chat_effort(chat)
    if effort:
        request["reasoning"] = {"effort": effort}
    fmt = chat.get("response_format")
    if isinstance(fmt, dict):
        if fmt.get("type") == "json_schema":
            converted = {"type": "json_schema"}
            converted.update(fmt.get("json_schema") or {})
            request["text"] = {"format": converted}
        elif fmt.get("type") == "json_object":
            request["text"] = {"format": {"type": "json_object"}}
    if isinstance(options.get("verbosity"), str):
        request.setdefault("text", {})["verbosity"] = options["verbosity"]
    if isinstance(options.get("service_tier"), str):
        request["service_tier"] = options["service_tier"]
    return request


def model_ids(body: Any) -> list[str]:
    obj = body if isinstance(body, dict) else {}
    if isinstance(obj.get("models"), list):
        return [m.get("slug") or m.get("id") for m in obj["models"]
                if isinstance(m, dict) and (m.get("visibility") or "list") == "list" and (m.get("slug") or m.get("id"))]
    return [m["id"] for m in obj.get("data") or [] if isinstance(m, dict) and isinstance(m.get("id"), str)]


def models_list(body: Any) -> dict[str, Any]:
    return {"object": "list", "data": [{"id": i, "object": "model", "owned_by": "chatgpt"} for i in model_ids(body)]}


SIGN_IN_AGAIN = "ChatGPT didn't accept this sign-in. Sign in again with /login chatgpt or in Dictator → Model."


def error_message(code: str | None, message: str | None, param: str | None, status: int) -> str:
    code = code or ""
    if code == "subscription_sharing_usage_limit_exceeded":
        return ("Your ChatGPT plan's usage limit for Dictator is reached. See ChatGPT → Settings → Usage, or switch to "
                "another provider in Dictator → Model.")
    if code == "usage_limit_reached":
        return ("Your ChatGPT plan's Codex usage limit is reached. It resets later; see ChatGPT → Settings → Usage, "
                "or switch to another provider in Dictator → Model.")
    if code == "usage_not_included":
        return "This ChatGPT plan doesn't include Codex. It needs ChatGPT Plus, Pro, Business or Enterprise."
    if code == "subscription_sharing_user_not_eligible":
        return "This ChatGPT account can't use its plan in other apps. It needs ChatGPT Plus or Pro."
    if code in ("subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable"):
        return "ChatGPT plan usage is temporarily unavailable. Try again in a minute."
    if code == "subscription_sharing_unsupported_capability":
        return f"ChatGPT doesn't support {f'“{param}”' if param else 'part of this request'} with a plan sign-in."
    if code in ("subscription_sharing_invalid_user", "chatpass_v2_scope_not_authorized",
                "chatpass_v2_invalid_authorization_context") or status == 401:
        return SIGN_IN_AGAIN
    if status == 403:
        return f"ChatGPT refused this request{': ' + message if message else '.'}"
    return message or f"ChatGPT answered {status}."


def sse(obj: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode() + b"\n\n"


def error_json(message: str, code: str | None) -> bytes:
    return json.dumps({"error": {"message": message, "type": "chatgpt", "code": code or ""}}).encode()


_ALLOWED_NAME = re.compile(r"^[A-Za-z0-9._/-]*")


class StreamTranslator:
    """Responses SSE events -> chat.completion.chunk SSE (streaming) or one chat.completion JSON.

    `feed()` and `finish()` return emissions: ("start", None) | ("chunk", bytes) | ("respond", (status, bytes)).
    """

    REPAIRED: ClassVar[dict[str, str]] = {"skill_view": "name"}
    LOOP_WINDOW, LOOP_HISTORY, LOOP_STRIDE, LOOP_ECHO, LOOP_PIECE = 4096, 16 * 1024, 2048, 1024, 16
    LOOP_SHARE, LOOP_CHECKS = 0.1, 3
    SHORT_ARGUMENTS: ClassVar[dict[str, int]] = {"skill_view": 512, "skills_list": 512, "tool_search": 2048, "tool_describe": 2048}
    IDLE_LIMIT = 3_000_000
    PENDING_LIMIT = 16 * 1024 * 1024

    def __init__(self, streaming: bool, model: str, output_limit: int | None = None, loop_guard: bool = True):
        self.streaming = streaming
        self.model = model
        self.output_limit = output_limit if output_limit is not None else self.output_limit_for(None)
        self.loop_guard = loop_guard
        self.created = int(time.time())
        self.status = 200
        self.pending = b""
        self.error_body = b""
        self.started = False
        self.finished = False
        self.id = "chatcmpl-harness"
        self.text = ""
        self.calls: list[dict[str, str]] = []
        self.finish_reason: str | None = None
        self.usage: dict[str, Any] | None = None
        self.failure: tuple[int, str, str | None] | None = None
        self.produced = 0
        self.capped = False
        self.runaway: str | None = None
        self.looping = False
        self._recent = bytearray()
        self._checked_at = 0
        self._loop_hits = 0
        self._idle = 0
        self._idle_types: dict[str, int] = {}
        self._last_type = ""

    @staticmethod
    def output_limit_for(max_tokens: int | None) -> int:
        return max(max_tokens or 32_000, 4_000) * 8

    def head(self, status: int) -> None:
        self.status = status

    # --- loop guard ---
    def _remember(self, delta: str) -> None:
        if not self.loop_guard:
            return
        self._recent += delta.encode()
        if len(self._recent) > self.LOOP_HISTORY + self.LOOP_HISTORY // 2:
            del self._recent[: len(self._recent) - self.LOOP_HISTORY]

    @classmethod
    def echoes(cls, data: bytes) -> bool:
        if len(data) < cls.LOOP_WINDOW:
            return False
        key = data[-cls.LOOP_ECHO:]
        limit = len(data) - cls.LOOP_ECHO
        first = data.find(key, 0, limit)
        if first < 0:
            return False
        return data.find(key, first + len(key), limit) >= 0

    @classmethod
    def repeats(cls, data: bytes) -> bool:
        tail = data[-cls.LOOP_WINDOW:]
        if len(tail) != cls.LOOP_WINDOW:
            return False
        total = len(tail) - cls.LOOP_PIECE + 1
        pieces = {tail[i:i + cls.LOOP_PIECE] for i in range(total)}
        return len(pieces) < total * cls.LOOP_SHARE

    # --- feeding ---
    def feed(self, data: bytes) -> list[tuple[str, Any]]:
        if self.capped:
            return []
        if self.status >= 400:
            if len(self.error_body) < 64_000:
                self.error_body += data
            return []
        self.pending += data
        if len(self.pending) > self.PENDING_LIMIT:
            self.capped = True
            self.failure = (502, "ChatGPT sent an answer Dictator couldn't read. Try again.", "unreadable")
            self.pending = b""
            return []
        out: list[tuple[str, Any]] = []
        while True:
            cut = [i for i in (self.pending.find(b"\n\n"), self.pending.find(b"\r\n\r\n")) if i >= 0]
            if not cut:
                break
            at = min(cut)
            sep = 4 if self.pending[at:at + 4] == b"\r\n\r\n" else 2
            block, self.pending = self.pending[:at], self.pending[at + sep:]
            before = (self.produced, len(self.calls), self.finish_reason, self.failure is None)
            out += self._handle(block)
            if before != (self.produced, len(self.calls), self.finish_reason, self.failure is None):
                self._idle, self._idle_types = 0, {}
            else:
                self._idle += len(block)
                self._idle_types[self._last_type] = self._idle_types.get(self._last_type, 0) + len(block)
            if self._idle > self.IDLE_LIMIT:
                self.runaway = max(self._idle_types, key=self._idle_types.get) if self._idle_types else "unknown"
                self.capped = True
                self.failure = (502, "ChatGPT got stuck sending the same kind of data without an answer. Try again.",
                                "runaway")
                self.pending = b""
                break
            if self.loop_guard and self.produced - self._checked_at >= self.LOOP_STRIDE:
                self._checked_at = self.produced
                recent = bytes(self._recent)
                self._loop_hits = self._loop_hits + 1 if (self.repeats(recent) or self.echoes(recent)) else 0
            if self.produced > self.output_limit or self._loop_hits >= self.LOOP_CHECKS:
                self.looping = self._loop_hits >= self.LOOP_CHECKS
                self.capped = True
                if self.finish_reason is None:
                    self.finish_reason = "length"
                self.pending = b""
                break
        return out

    def finish(self, transport_error: str | None = None) -> list[tuple[str, Any]]:
        if self.finished:
            return []
        self.finished = True
        if self.status >= 400:
            try:
                obj = json.loads(self.error_body or b"{}")
            except ValueError:
                obj = {}
            obj = obj if isinstance(obj, dict) else {}
            error = obj.get("error") if isinstance(obj.get("error"), dict) else {}
            detail = error.get("message") or obj.get("detail") or (
                self.error_body[:300].decode("utf-8", "replace") if self.error_body else None)
            code = error.get("code") or error.get("type")
            code = code if isinstance(code, str) else None
            message = error_message(code, detail, error.get("param"), self.status)
            return [("respond", (self.status, error_json(message, code)))]
        out: list[tuple[str, Any]] = []
        if self.pending:
            out += self._handle(self.pending)
            self.pending = b""
        if self.failure is None and self.finish_reason is None:
            msg = f"The ChatGPT connection broke: {transport_error}" if transport_error \
                else "ChatGPT ended the answer early. Try again."
            self.failure = (502, msg, None)
        if self.failure is not None:
            status, message, code = self.failure
            if self.streaming and self.started:
                out.append(("chunk", sse({"error": {"message": message, "type": "chatgpt", "code": code or ""}})))
                out.append(("chunk", b"data: [DONE]\n\n"))
            else:
                out.append(("respond", (status, error_json(message, code))))
            return out
        if self.streaming:
            out += self._start()
            last = self._chunk({}, self.finish_reason)
            if self.usage:
                last["usage"] = self.usage
            out.append(("chunk", sse(last)))
            out.append(("chunk", b"data: [DONE]\n\n"))
        else:
            message: dict[str, Any] = {"role": "assistant", "content": None if not self.text and self.calls else self.text}
            if self.calls:
                message["tool_calls"] = [{"id": c["call_id"], "type": "function",
                                          "function": {"name": c["name"], "arguments": c["arguments"]}}
                                         for c in self.calls]
            obj: dict[str, Any] = {"id": self.id, "object": "chat.completion", "created": self.created,
                                   "model": self.model, "choices": [{"index": 0, "message": message,
                                                                     "finish_reason": self.finish_reason or "stop"}]}
            if self.usage:
                obj["usage"] = self.usage
            out.append(("respond", (200, json.dumps(obj, ensure_ascii=False).encode())))
        return out

    # --- events ---
    def _handle(self, block: bytes) -> list[tuple[str, Any]]:
        lines = block.decode("utf-8", "replace").splitlines()
        payload = "".join(line[5:].strip() for line in lines if line.startswith("data:"))
        try:
            event = json.loads(payload) if payload and payload != "[DONE]" else None
        except ValueError:
            event = None
        if not isinstance(event, dict):
            self._last_type = "unparsed"
            return []
        kind = event.get("type") if isinstance(event.get("type"), str) else "untyped"
        self._last_type = kind
        if kind in ("response.created", "response.in_progress"):
            response = event.get("response")
            if isinstance(response, dict) and isinstance(response.get("id"), str):
                self.id = response["id"]
            return []
        if kind == "response.output_text.delta":
            delta = event.get("delta")
            if not isinstance(delta, str) or not delta:
                return []
            self.text += delta
            self.produced += len(delta.encode())
            self._remember(delta)
            return self._start() + [("chunk", sse(self._chunk({"content": delta}, None)))] if self.streaming else []
        if kind == "response.output_item.added":
            item = event.get("item")
            if not (isinstance(item, dict) and item.get("type") == "function_call"):
                return []
            call = {"item_id": item.get("id") or str(uuid.uuid4()), "call_id": item.get("call_id") or f"call_{len(self.calls)}",
                    "name": item.get("name") or "", "arguments": ""}
            self.calls.append(call)
            delta = {"tool_calls": [{"index": len(self.calls) - 1, "id": call["call_id"], "type": "function",
                                     "function": {"name": call["name"], "arguments": ""}}]}
            return self._start() + [("chunk", sse(self._chunk(delta, None)))] if self.streaming else []
        if kind == "response.function_call_arguments.delta":
            delta = event.get("delta")
            index = next((i for i, c in enumerate(self.calls) if c["item_id"] == event.get("item_id")), None)
            if not isinstance(delta, str) or index is None:
                return []
            call = self.calls[index]
            call["arguments"] += delta
            self.produced += len(delta.encode())
            self._remember(delta)
            limit = self.SHORT_ARGUMENTS.get(call["name"])
            if limit is not None and len(call["arguments"].encode()) > limit:
                self._loop_hits = self.LOOP_CHECKS
            if call["name"] in self.REPAIRED:
                return []
            return [("chunk", sse(self._chunk({"tool_calls": [{"index": index, "function": {"arguments": delta}}]},
                                              None)))] if self.streaming else []
        if kind == "response.output_item.done":
            item = event.get("item")
            if not (isinstance(item, dict) and item.get("type") == "function_call"):
                return []
            out: list[tuple[str, Any]] = []
            index = next((i for i, c in enumerate(self.calls) if c["item_id"] == item.get("id")), None)
            if index is None:
                self.calls.append({"item_id": item.get("id") or "", "call_id": item.get("call_id") or f"call_{len(self.calls)}",
                                   "name": item.get("name") or "", "arguments": ""})
                index = len(self.calls) - 1
                if self.streaming:
                    c = self.calls[index]
                    out += self._start() + [("chunk", sse(self._chunk({"tool_calls": [{
                        "index": index, "id": c["call_id"], "type": "function",
                        "function": {"name": c["name"], "arguments": ""}}]}, None)))]
            call = self.calls[index]
            full = item.get("arguments") if isinstance(item.get("arguments"), str) else ""
            if call["name"] in self.REPAIRED:
                repaired = self.repair(call["name"], full or call["arguments"])
                call["arguments"] = repaired
                if self.streaming:
                    out.append(("chunk", sse(self._chunk({"tool_calls": [{"index": index, "function": {
                        "arguments": repaired}}]}, None))))
                return out
            sent = call["arguments"]
            if len(full) > len(sent) and full.startswith(sent):
                rest = full[len(sent):]
                call["arguments"] = full
                if self.streaming:
                    out.append(("chunk", sse(self._chunk({"tool_calls": [{"index": index, "function": {
                        "arguments": rest}}]}, None))))
            return out
        if kind in ("response.completed", "response.incomplete"):
            response = event.get("response") if isinstance(event.get("response"), dict) else {}
            usage = response.get("usage")
            if isinstance(usage, dict):
                prompt = int(usage.get("input_tokens") or 0)
                output = int(usage.get("output_tokens") or 0)
                cached = int(((usage.get("input_tokens_details") or {}).get("cached_tokens")) or 0)
                self.usage = {"prompt_tokens": prompt, "completion_tokens": output,
                              "total_tokens": int(usage.get("total_tokens") or prompt + output),
                              "prompt_tokens_details": {"cached_tokens": cached}}
            if kind == "response.incomplete" or response.get("status") == "incomplete":
                self.finish_reason = "length"
            else:
                self.finish_reason = "tool_calls" if self.calls else "stop"
            return []
        if kind in ("response.failed", "error"):
            response = event.get("response") if isinstance(event.get("response"), dict) else {}
            error = response.get("error") if isinstance(response.get("error"), dict) else (
                event.get("error") if isinstance(event.get("error"), dict) else event)
            code = error.get("code") if isinstance(error.get("code"), str) else (
                error.get("type") if isinstance(error.get("type"), str) else None)
            if code in ("subscription_sharing_usage_limit_exceeded", "rate_limit_exceeded", "usage_limit_reached"):
                status = 429
            elif code in ("subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable", "server_error"):
                status = 503
            elif code in ("subscription_sharing_unsupported_capability", "invalid_request_error"):
                status = 400
            else:
                status = 502
            self.failure = (status, error_message(code, error.get("message"), error.get("param"), status), code)
            return []
        return []

    @classmethod
    def repair(cls, name: str, arguments: str) -> str:
        key = cls.REPAIRED.get(name)
        try:
            obj = json.loads(arguments)
        except ValueError:
            return arguments
        if key is None or not isinstance(obj, dict) or not isinstance(obj.get(key), str):
            return arguments
        value = obj[key]
        clean = _ALLOWED_NAME.match(value.strip()).group(0)
        if not clean or clean == value:
            return arguments
        obj[key] = clean
        return json.dumps(obj, ensure_ascii=False)

    def _start(self) -> list[tuple[str, Any]]:
        if self.started:
            return []
        self.started = True
        return [("start", None), ("chunk", sse(self._chunk({"role": "assistant", "content": ""}, None)))]

    def _chunk(self, delta: dict[str, Any], finish: str | None) -> dict[str, Any]:
        return {"id": self.id, "object": "chat.completion.chunk", "created": self.created, "model": self.model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
