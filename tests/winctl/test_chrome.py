"""The user's Chrome as a host MCP server: on/off from the app keeps the user's own rule changes."""
from __future__ import annotations

from dictator.winctl import chrome
from dictator.winctl.mcp_servers import MCPServers


async def _never(_request):  # the app turns Chrome on without a prompt
    raise AssertionError("no prompt expected")


def test_enable_adds_chrome_with_browser_rules(tmp_path):
    servers = MCPServers(tmp_path / "mcp.json", confirm=_never)
    server = chrome.enable(servers, True)
    assert server is not None and server.enabled and server.id == "chrome"
    assert server.command == "npx" and "--browser" in server.args and "chrome" in server.args
    assert server.rule("browser_navigate") == "allow"
    assert server.rule("browser_file_upload") == "confirm"
    assert server.rule("browser_run_code_unsafe") == "confirm"


def test_disable_then_enable_keeps_user_rules(tmp_path):
    servers = MCPServers(tmp_path / "mcp.json", confirm=_never)
    chrome.enable(servers, True)
    server = servers.find("chrome")
    server.rules["browser_type"] = "deny"
    servers.save(server)
    chrome.enable(servers, False)
    assert servers.find("chrome").enabled is False
    chrome.enable(servers, True)
    again = servers.find("chrome")
    assert again.enabled and again.rule("browser_type") == "deny"
