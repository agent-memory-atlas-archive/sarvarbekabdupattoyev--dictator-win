import json

import pytest

from dictator.winctl.mcp_import import ImportError_, all_servers, name_from_command, parse, read_claude_desktop, split


def test_plain_command():
    p = parse("xcrun mcpbridge")
    assert (p.command, p.args, p.suggested_name) == ("xcrun", ["mcpbridge"], "Xcode")


def test_command_with_environment_and_prompt():
    p = parse("$ API_KEY=abc npx -y @acme/crm-mcp@1.2")
    assert p.env == {"API_KEY": "abc"}
    assert (p.command, p.args) == ("npx", ["-y", "@acme/crm-mcp@1.2"])
    assert p.suggested_name == "crm"


def test_url():
    p = parse("https://mcp.linear.app/sse")
    assert p.url == "https://mcp.linear.app/sse" and p.is_remote
    assert p.suggested_name == "linear"


def test_slash_command_with_command_and_preset():
    p = parse("/mcp add xcode Xcode xcrun mcpbridge")
    assert (p.name, p.command, p.args) == ("Xcode", "xcrun", ["mcpbridge"])
    assert parse("/mcp add blender").preset_id == "blender"


def test_claude_stdio():
    p = parse("claude mcp add --transport stdio -s user -e TOKEN=1 xcode -- xcrun mcpbridge --verbose")
    assert (p.name, p.command, p.args, p.env) == ("xcode", "xcrun", ["mcpbridge", "--verbose"], {"TOKEN": "1"})


def test_claude_without_separator_keeps_command_flags():
    p = parse("claude mcp add files npx -y @modelcontextprotocol/server-filesystem ~/Projects")
    assert (p.name, p.command) == ("files", "npx")
    assert p.args == ["-y", "@modelcontextprotocol/server-filesystem", "~/Projects"]


def test_claude_http_and_codex_url():
    assert parse("claude mcp add --transport http notion https://mcp.notion.com/mcp").url == "https://mcp.notion.com/mcp"
    p = parse("codex mcp add figma --url https://mcp.figma.com/mcp")
    assert (p.name, p.url) == ("figma", "https://mcp.figma.com/mcp")


def test_claude_add_json():
    p = parse("claude mcp add-json xcode '{\"type\":\"stdio\",\"command\":\"xcrun\",\"args\":[\"mcpbridge\"]}'")
    assert (p.name, p.command, p.args) == ("xcode", "xcrun", ["mcpbridge"])


def test_mcp_servers_json():
    p = parse('{"mcpServers": {"xcode": {"command": "xcrun", "args": ["mcpbridge"], "env": {"DEBUG": "1"}}}}')
    assert (p.name, p.command, p.args, p.env) == ("xcode", "xcrun", ["mcpbridge"], {"DEBUG": "1"})


def test_vscode_servers_and_fragment():
    assert parse('{"servers": {"linear": {"type": "http", "url": "https://mcp.linear.app/mcp"}}}').url == \
        "https://mcp.linear.app/mcp"
    p = parse('"xcode": { "command": "xcrun mcpbridge" },')
    assert (p.name, p.command, p.args) == ("xcode", "xcrun", ["mcpbridge"])


@pytest.mark.parametrize("text", ['{"foo": 1}', "/mcp remove xcode", "  ", "--flag only", "claude mcp list"])
def test_rejects_garbage(text):
    with pytest.raises(ImportError_):
        parse(text)


def test_windows_paths_keep_backslashes():
    p = parse(r'npx -y @modelcontextprotocol/server-filesystem "C:\Users\me\My Documents" C:\work')
    assert p.args == ["-y", "@modelcontextprotocol/server-filesystem", r"C:\Users\me\My Documents", r"C:\work"]
    assert split(r'a "b \"c\"" d') == ["a", 'b "c"', "d"]
    assert split('x "" y') == ["x", "", "y"]


def test_powershell_and_cmd_line_continuations():
    p = parse("npx -y `\n some-mcp-server")
    assert p.args == ["-y", "some-mcp-server"]
    p = parse("npx -y ^\r\n other-mcp")
    assert p.args == ["-y", "other-mcp"]


@pytest.mark.parametrize("command,args,name", [
    ("npx", ["-y", "@modelcontextprotocol/server-filesystem"], "filesystem"),
    ("uvx", ["mcp-server-git"], "git"),
    (r"C:\tools\blender-mcp.exe", [], "blender"),
    ("npx.cmd", ["-y", "github-mcp-server@latest"], "github"),
    ("python", ["-m", "weather.py"], "weather"),
    ("docker", ["run", "-i", "--rm", "ghcr.io/acme/notes-mcp"], "notes"),
])
def test_names_from_commands(command, args, name):
    assert name_from_command(command, args) == name


def test_claude_desktop_config_is_read_only_on_request(tmp_path):
    config = tmp_path / "claude_desktop_config.json"
    config.write_text(json.dumps({"mcpServers": {
        "fs": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:\\Users\\me"]},
        "remote": {"url": "https://mcp.example.com/mcp"},
        "broken": {"nothing": True}}, "globalShortcut": "x"}), encoding="utf-8")
    servers = read_claude_desktop(config)
    assert [s.name for s in servers] == ["fs", "remote"]
    assert servers[0].args[-1] == "C:\\Users\\me"
    assert servers[1].url == "https://mcp.example.com/mcp"
    with pytest.raises(ImportError_):
        read_claude_desktop(tmp_path / "missing.json")


def test_all_servers_falls_back_to_single_paste():
    assert [s.command for s in all_servers("uvx mcp-server-time")] == ["uvx"]
