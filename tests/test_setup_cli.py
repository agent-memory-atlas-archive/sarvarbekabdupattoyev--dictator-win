import json

from dictator.app import setup
from dictator.cli import dictator_mcp
from dictator.core.harness import Harness
from dictator.core.paths import Paths


def test_mcp_lists_and_guides():
    out = dictator_mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = {t["name"] for t in out["result"]["tools"]}
    assert {"dictator_doctor", "dictator_set_provider", "dictator_launch"} <= names
    g = dictator_mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                             "params": {"name": "dictator_guide", "arguments": {}}})
    assert "playbook" in g["result"]["content"][0]["text"]
    assert dictator_mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    bad = dictator_mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})
    assert bad["error"]["code"] == -32601


async def test_setup_provider_only_once(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    h = Harness(Paths(tmp_path))
    setup.install(h)
    act = h.components["setup_actions"]
    res = await act["provider"]({"provider": "openrouter", "apiKey": "sk-or-123456789"})
    assert res["ok"] and h.secrets.get("llm-openrouter") == "sk-or-123456789" and h.config.providerConfigured
    assert h.secrets.get("llm") is None                 # never a shared key another provider could be sent
    try:
        await act["provider"]({"provider": "openai", "apiKey": "sk-other-12345"})
        raise AssertionError("must refuse")
    except PermissionError:
        pass
    steps = await h.components["doctor"]()
    assert json.dumps(steps) and steps[0]["id"] == "provider"


async def test_setup_rejects_unknown_page_and_prefs_filtered(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    h = Harness(Paths(tmp_path))
    setup.install(h)
    act = h.components["setup_actions"]
    try:
        await act["open"]({"page": "C:/Windows/System32/cmd.exe"})
        raise AssertionError("must refuse")
    except ValueError:
        pass
    res = await act["preferences"]({"keepAwake": True, "internet": True})
    assert res == {"ok": True, "keepAwake": True} and h.config.internet is True  # untouched default
