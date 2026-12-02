"""The action catalog: names, schemas, groups, titles, rules, timeouts, coverage."""

from __future__ import annotations

import json

import pytest

from dictator.telegram import catalog_spec as spec
from dictator.telegram import executor
from dictator.telegram.catalog import CATALOG, DATA, default_timeout

JSON_TYPES = {"string", "integer", "number", "boolean", "array", "object"}


def test_343_tools_and_17_groups():
    assert len(CATALOG.tools) == 343
    assert not (spec.DEVELOPER_ONLY & set(CATALOG.tools))
    assert len(CATALOG.groups) == 17
    upstream = json.loads((DATA / "titles.json").read_text(encoding="utf-8"))
    assert set(upstream["tools"]) - spec.DEVELOPER_ONLY == set(CATALOG.tools)


def _check_schema(name: str, schema: dict) -> None:
    assert schema["type"] in JSON_TYPES, (name, schema)
    if schema["type"] == "array":
        assert schema["items"]["type"] in JSON_TYPES, (name, schema)
    if "enum" in schema:
        assert schema["type"] == "string" and schema["enum"], (name, schema)


@pytest.mark.parametrize("name", sorted(CATALOG.tools))
def test_schema_is_valid_mcp(name):
    tool = CATALOG.tools[name]
    mcp = tool.mcp()
    assert mcp["name"] == name and mcp["description"]
    schema = mcp["inputSchema"]
    assert schema["type"] == "object"
    for pname, pschema in schema["properties"].items():
        assert pname.isidentifier(), (name, pname)
        _check_schema(f"{name}.{pname}", pschema)
    assert set(schema.get("required", [])) <= set(schema["properties"])
    json.dumps(mcp)  # serializable
    assert tool.rule in ("allow", "confirm") and tool.kind in ("read", "write")


def test_every_tool_has_titles_in_three_languages():
    for gid in CATALOG.groups:
        for lang in ("uz", "en", "ru"):
            assert CATALOG.group_title(gid, lang) != gid
    for tool in CATALOG.tools.values():
        assert tool.title("uz") != tool.name, tool.name
        assert tool.title("en") != tool.name
        assert tool.titles.get("ru", {}).get("title"), tool.name


def test_known_rules_and_kinds():
    rules = CATALOG.default_rules
    for name in (
        "read_messages",
        "list_chats",
        "search_messages",
        "unread_chats",
        "chat_info",
        "list_contacts",
        "my_profile",
        "search_public",
    ):
        assert rules[name] == "allow"
    for name in (
        "send_message",
        "edit_message",
        "delete_messages",
        "send_file",
        "forward_messages",
        "block_user",
        "leave_chat",
        "set_privacy",
        "addon_apply",
        "loom_write_screen",
    ):
        assert rules[name] == "confirm"
    assert CATALOG.tools["draft_message"].writes and rules["draft_message"] == "allow"


def test_timeouts_follow_the_broker():
    assert CATALOG.timeout("send_file") == 300
    assert CATALOG.timeout("download_media") == 300
    assert CATALOG.timeout("create_app_theme") == 200
    assert CATALOG.timeout("set_app_appearance") == 120
    assert CATALOG.timeout("read_messages") == 60
    assert CATALOG.timeout("send_message") == 180
    assert default_timeout("x", "allow") == 60


def test_policy_lists_name_real_tools():
    for group in (
        spec.FULL_ACCESS_ASKS,
        spec.EVAL_READ_ACTIONS,
        spec.LOCKDOWN_INTERACTIVE,
        spec.LOCKDOWN_BUILDING,
        spec.PARALLEL_READS,
        spec.WRITE_ARGS,
    ):
        assert set(group) <= set(CATALOG.tools)
    assert len(spec.PARALLEL_READS) == 14


def test_every_tool_is_implemented_or_explained():
    executor._load_handlers()
    missing = [n for n in CATALOG.tools if n not in executor.HANDLERS and n not in executor.UNAVAILABLE]
    assert missing == []
    assert not (set(executor.HANDLERS) & set(executor.UNAVAILABLE))
    for reason in executor.UNAVAILABLE.values():
        assert "{action}" in reason


def test_unavailable_on_windows_is_model_readable():
    ex = executor.TelethonExecutor(None)
    text = ex.why_unavailable("addon_apply")
    assert "Telegram for macOS" in text and "addon_apply" in text and "don't retry" in text
    assert "Telegram Desktop" in ex.why_unavailable("clear_cache")
    assert ex.why_unavailable("send_message") is None
    available = ex.available_actions()
    assert "send_message" in available and "addon_apply" not in available and "ui_press" not in available


def test_export_shape():
    data = CATALOG.export()
    assert {"groups", "tools"} == set(data)
    assert len(data["tools"]) == 343
    assert {"name", "group", "title", "subtitle", "rule", "description", "parameters", "required"} <= set(
        data["tools"][0]
    )
