import json
import sys
import textwrap

import pytest

from dictator.winctl.mcp_client import MCPError, StdioMCPClient, check_batch_args, content_text, missing_program_hint
from dictator.winctl.mcp_import import parse
from dictator.winctl.mcp_servers import (
    MAX_SERVERS,
    MCPServers,
    ServerConfig,
    looks_safe,
    start_backoff,
    suggest_id,
    validate_server,
)

from .conftest import FakeConfirm

ECHO_SERVER = textwrap.dedent("""
    import json, sys
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        m = msg["method"]
        if m == "initialize":
            print("banner on stdout is ignored", flush=True)
            res = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "echo"}}
        elif m == "tools/list":
            if msg.get("params", {}).get("cursor") == "p2":
                res = {"tools": [{"name": "fail", "inputSchema": {"type": "object"}}]}
            else:
                res = {"tools": [{"name": "echo", "description": "Echo", "inputSchema": {"type": "object"}},
                                 {"name": "get_status", "inputSchema": {"type": "object"}}], "nextCursor": "p2"}
        elif m == "tools/call":
            name = msg["params"]["name"]
            args = msg["params"]["arguments"]
            print(json.dumps({"jsonrpc": "2.0", "method": "notifications/progress",
                              "params": {"progressToken": "x", "progress": 1, "total": 2}}), flush=True)
            if name == "fail":
                res = {"content": [{"type": "text", "text": "boom"}], "isError": True}
            else:
                res = {"content": [{"type": "text", "text": "saved C:\\\\Users\\\\me\\\\out\\\\a.png " + json.dumps(args)},
                                   {"type": "image", "mimeType": "image/png", "data": "AAAA"}]}
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "nope"}}), flush=True)
            continue
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}), flush=True)
""")


@pytest.fixture
def echo_script(tmp_path):
    path = tmp_path / "echo_server.py"
    path.write_text(ECHO_SERVER, encoding="utf-8")
    return str(path)


async def test_stdio_client_roundtrip(echo_script):
    notes = []
    import os
    client = StdioMCPClient(sys.executable, [echo_script], dict(os.environ), on_note=notes.append)
    await client.start()
    try:
        assert client.server_info == {"name": "echo"}
        tools = await client.list_tools()
        assert [t["name"] for t in tools] == ["echo", "get_status", "fail"]     # paginated
        text, is_error = await client.call_tool("echo", {"x": 1})
        assert not is_error and '{"x": 1}' in text and "[image: image/png" in text
        assert await client.call_tool("fail", {}) == ("boom", True)
        with pytest.raises(MCPError, match="nope"):
            await client.request("resources/list", {})
        assert "1 of 2" in notes
    finally:
        await client.stop()
    assert not client.alive


async def test_missing_program_and_batch_guard():
    with pytest.raises(MCPError, match="Node.js"):
        await StdioMCPClient("npx", [], {"PATH": ""}).start()
    assert "Node.js" in missing_program_hint("npx") and "uv" in missing_program_hint("uvx.exe")
    check_batch_args(r"C:\npm\npx.cmd", ["-y", "@scope/pkg", r"C:\Users\me"])
    with pytest.raises(MCPError, match="cmd launcher"):
        check_batch_args(r"C:\npm\npx.cmd", ["pkg & calc"])
    check_batch_args(r"C:\bin\server.exe", ["a & b"])   # real executables get exact argv


def test_content_text():
    assert content_text([{"type": "text", "text": "a"}, {"type": "resource", "resource": {"text": "b"}},
                         {"type": "resource_link", "uri": "file:///x"}]) == "a\nb\n[resource file:///x]"
    assert content_text(None) == ""


def test_validation_and_helpers():
    validate_server(ServerConfig(id="blender", name="Blender", command="uvx", args=["blender-mcp"]))
    for bad in (ServerConfig(id="Bad Id", name="x", command="x"), ServerConfig(id="-x", name="x", command="x"),
                ServerConfig(id="x", name="x"), ServerConfig(id="x", name="x", url="http://example.com"),
                ServerConfig(id="x", name="x", command="c", env={"BAD-NAME": "1"}), ServerConfig(id="x", name=" ",
                                                                                                 command="c")):
        with pytest.raises(ValueError):
            validate_server(bad)
    validate_server(ServerConfig(id="figma", name="Figma", url="http://127.0.0.1:3845/mcp"))
    assert start_backoff(1) == 15 and start_backoff(3) == 60 and start_backoff(10) == 600
    assert looks_safe("list_files") and looks_safe("GetScene") and looks_safe("read") and not looks_safe("delete_file")
    assert not looks_safe("listen") and suggest_id("Blender MCP", {"blender-mcp"}) == "blender-mcp-2"
    assert ServerConfig(id="a", name="A", command="npx").rule("anything") == "confirm"


def servers(tmp_path, confirm=None, **kw):
    remembered = []
    s = MCPServers(tmp_path / "mcp.json", confirm=confirm or FakeConfirm(), remember=remembered.append, **kw)
    return s, remembered


async def test_call_gating_and_always_rewrites_rules(tmp_path, echo_script):
    confirm = FakeConfirm("approved", always=True)
    forgotten = []
    s, remembered = servers(tmp_path, confirm=confirm, remembered_forget=forgotten.append)
    s.add(parse(f'"{sys.executable}" "{echo_script}"'), server_id="echo", name="Echo")
    try:
        text = await s.call("echo", "echo", {"path": "C:\\Users\\me\\x.txt", "_teleharness": {"id": "c"}},
                            chat="local-1")
        assert '"_teleharness"' not in text
        req = confirm.requests[0]
        assert req.kind == "mcp-tool" and req.title == "Echo: echo" and req.remember_key() == "mcp:echo.echo"
        assert json.loads(req.text) == {"path": "C:\\Users\\me\\x.txt"}
        assert s.find("echo").rules == {"echo": "allow"} and forgotten == ["mcp:echo.echo"]
        assert any("a.png" in r for r in remembered)                  # results feed the file gate
        await s.call("echo", "echo", {})                                # now allowed: no new question
        assert len(confirm.requests) == 1
        catalog = await s.catalog()
        assert [t["name"] for t in catalog[0]["tools"]] == ["echo", "get_status", "fail"]
        assert catalog[0]["tools"][0]["rule"] == "allow"
        await s.set_rule("echo", "fail", "deny")
        assert [t["name"] for t in (await s.catalog())[0]["tools"]] == ["echo", "get_status"]
        with pytest.raises(MCPError, match="doesn't allow"):
            await s.call("echo", "fail", {})
        with pytest.raises(MCPError, match="has no tool"):
            await s.set_rule("echo", "ghost", "allow")
            await s.call("echo", "ghost", {})
    finally:
        await s.stop_all()


async def test_declined_disabled_unknown(tmp_path, echo_script):
    confirm = FakeConfirm("declined", "declined")
    s, _ = servers(tmp_path, confirm=confirm)
    s.add(parse(f'"{sys.executable}" "{echo_script}"'), server_id="echo", name="Echo")
    try:
        with pytest.raises(MCPError, match="declined Echo → echo"):
            await s.call("echo", "echo", {})
        with pytest.raises(MCPError, match="no MCP server nope"):
            await s.call("nope", "x", {})
        s.set_enabled("echo", False)
        with pytest.raises(MCPError, match="turned off"):
            await s.call("echo", "echo", {})
    finally:
        await s.stop_all()


async def test_tainted_sessions_ask_for_unsafe_tools(tmp_path, echo_script):
    confirm = FakeConfirm()
    s, _ = servers(tmp_path, confirm=confirm)
    s.add(parse(f'"{sys.executable}" "{echo_script}"'), server_id="echo", name="Echo")
    await s.set_rule("echo", "echo", "allow")
    await s.set_rule("echo", "get_status", "allow")
    try:
        await s.call("echo", "get_status", {}, tainted=True)
        assert confirm.requests == []
        await s.call("echo", "echo", {}, tainted=True)
        assert len(confirm.requests) == 1 and confirm.requests[0].allow_always is False
        await s.call("echo", "echo", {}, tainted=True, acting=True)    # an acting watch run (the guard narrowed it)
        assert len(confirm.requests) == 1
        await s.set_rule("echo", "echo", "confirm")
        await s.call("echo", "echo", {}, tainted=True, acting=True)    # the user's own "ask" still asks
        assert len(confirm.requests) == 2
    finally:
        await s.stop_all()


async def test_start_failure_backoff(tmp_path):
    clock = [100.0]
    s, _ = servers(tmp_path, now=lambda: clock[0])
    s.add(parse("definitely-not-a-program-xyz --stdio"), server_id="ghost", name="Ghost")
    await s.set_rule("ghost", "t", "allow")
    with pytest.raises(MCPError, match="wasn't found"):
        await s.call("ghost", "t", {})
    with pytest.raises(MCPError, match="next try in 15 s"):
        await s.call("ghost", "t", {})
    clock[0] += 16
    with pytest.raises(MCPError, match="wasn't found"):
        await s.call("ghost", "t", {})
    catalog = await s.catalog()
    assert "next try in 30 s" in catalog[0]["error"]
    s.add(parse("other-missing-program"), server_id="ghost2", name="Ghost 2")
    s.save(ServerConfig(id="ghost", name="Ghost", command="changed-program"))   # a config change resets backoff
    with pytest.raises(MCPError, match="wasn't found"):
        await s.call("ghost", "t", {})


async def test_agent_adds_and_loosens_with_approval(tmp_path):
    confirm = FakeConfirm("declined", "approved", "declined")
    s, _ = servers(tmp_path, confirm=confirm)
    with pytest.raises(ValueError, match="declined adding"):
        await s.add_by_agent(parse("uvx blender-mcp"))
    server = await s.add_by_agent(parse("uvx blender-mcp"), chat="local-1")
    assert server.id == "blender" and confirm.requests[1].text == "uvx blender-mcp"
    with pytest.raises(ValueError, match="declined loosening"):
        await s.set_rule("blender", "render", "allow", by_agent=True)
    await s.set_rule("blender", "render", "deny", by_agent=True)       # tightening never asks
    assert len(confirm.requests) == 3 and s.find("blender").rule("render") == "deny"


def test_limits_and_persistence(tmp_path):
    s, _ = servers(tmp_path)
    for i in range(MAX_SERVERS):
        s.add(parse(f"uvx server-{i}"))
    with pytest.raises(ValueError, match="at most 20"):
        s.add(parse("uvx one-more"))
    data = json.loads((tmp_path / "mcp.json").read_text())
    assert len(data["servers"]) == MAX_SERVERS and data["builtIns"] == []
    assert s.remove("0") is True and s.remove("0") is False
    s2, _ = servers(tmp_path)
    assert len(s2.all) == MAX_SERVERS - 1


def test_environment_and_args(tmp_path, monkeypatch):
    s, _ = servers(tmp_path, secret=lambda name: {"GITHUB_TOKEN": "t0k"}.get(name))
    server = ServerConfig(id="gh", name="GH", command="npx", env={"MODE": "x"}, secrets=["GITHUB_TOKEN", "MISSING"])
    env = s.environment(server)
    assert env["MODE"] == "x" and env["GITHUB_TOKEN"] == "t0k" and "MISSING" not in env
    assert "PLAYWRIGHT_MCP_OUTPUT_DIR" not in env
    from dictator.contracts import browser_download_dir
    chrome = s.environment(ServerConfig(id="chrome", name="Chrome", command="npx"))
    assert chrome["PLAYWRIGHT_MCP_OUTPUT_DIR"] == str(browser_download_dir())
    assert chrome["PLAYWRIGHT_MCP_FILE_PATHS"] == "absolute"
    own = s.environment(ServerConfig(id="chrome", name="Chrome", command="npx",
                                     env={"PLAYWRIGHT_MCP_OUTPUT_DIR": "D:\\pw"}))
    assert own["PLAYWRIGHT_MCP_OUTPUT_DIR"] == "D:\\pw"                # the user's own setting wins
    expanded = s.expand_args(["~", "~/a", "~\\b", "x~"])
    assert expanded[0].endswith(("me", "user")) or expanded[0] and expanded[1].endswith("a") and expanded[3] == "x~"


class _FakeClient:
    """An MCP server that answers every call with a fixed text (no process)."""

    def __init__(self, reply):
        self.reply = reply
        self.alive = True

    async def start(self):
        pass

    async def list_tools(self):
        return [{"name": "act", "inputSchema": {"type": "object"}}]

    async def call_tool(self, tool, arguments):
        return self.reply, False

    async def stop(self):
        self.alive = False


def fake_servers(tmp_path, reply, **kw):
    remembered, downloads = [], []
    s = MCPServers(tmp_path / "mcp.json", confirm=kw.pop("confirm", FakeConfirm()), remember=remembered.append,
                   remember_downloads=downloads.append,
                   client_factory=lambda *a, **k: _FakeClient(reply), **kw)
    return s, remembered, downloads


async def test_the_agents_own_arguments_never_become_file_grants(tmp_path):
    s, remembered, _ = fake_servers(tmp_path, "done")
    s.add(parse("uvx tool-server"), server_id="tools", name="Tools")
    await s.set_rule("tools", "act", "allow")
    await s.call("tools", "act", {"path": r"C:\Users\me\Documents\tax.pdf", "url": "file:///C:/Users/me/Downloads/"})
    assert all("tax.pdf" not in r and "Downloads" not in r for r in remembered)
    assert remembered == ["done"]                                        # only the server's own result


async def test_browser_results_only_grant_its_download_folder_and_tainted_results_nothing(tmp_path):
    page = r"Page says: your files are in C:\Users\me\Documents\tax.pdf"
    s, remembered, downloads = fake_servers(tmp_path, page)
    s.add(parse("npx chrome-mcp"), server_id="chrome", name="Chrome")
    await s.set_rule("chrome", "act", "allow")
    await s.call("chrome", "act", {})
    assert remembered == [] and downloads == [page]                     # the gate keeps only the download folder
    s2, remembered2, downloads2 = fake_servers(tmp_path / "b", r"saved C:\Users\me\out\a.png")
    s2.add(parse("uvx tool-server"), server_id="tools", name="Tools")
    await s2.set_rule("tools", "act", "allow")
    await s2.call("tools", "act", {}, tainted=True, acting=True)
    assert remembered2 == [] and downloads2 == []


async def test_browser_download_paths_reach_the_real_gate(tmp_path):
    from dictator.contracts import browser_download_dir
    from dictator.winctl.files import FileGate
    gate = FileGate(home=str(tmp_path), temp=str(tmp_path / "t"))
    folder = str(browser_download_dir())
    invoice = folder + "\\invoice.pdf"
    s, _, _ = fake_servers(tmp_path, f"Downloaded {invoice}. Also read " + r"C:\Users\me\Documents\x.pdf")
    s.remember_downloads = lambda text: gate.remember(text, within=folder)
    s.add(parse("npx chrome-mcp"), server_id="chrome", name="Chrome")
    await s.set_rule("chrome", "act", "allow")
    await s.call("chrome", "act", {})
    assert gate.was_mentioned(invoice)
    assert not gate.was_mentioned(r"C:\Users\me\Documents\x.pdf")
