"""Claude Code: default model in its settings.json, the status line bridge for plan limits, token totals from logs."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import UTC, datetime

import pytest

from dictator.proxy import claude_code, install
from dictator.proxy.claude_code import Bridge, LogScanner


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "claude config"            # a space, as in "C:/Users/John Smith/.claude"
    path.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(path))
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    return path


def test_model_is_read_and_written_in_claude_codes_settings(config, monkeypatch):
    settings = config / "settings.json"
    assert claude_code.current_model() == ("default", "default")
    settings.write_text(json.dumps({"theme": "dark", "permissions": {"allow": ["Bash(ls)"]}}, indent=2))
    claude_code.set_model("opus")
    data = json.loads(settings.read_text())
    assert data == {"theme": "dark", "permissions": {"allow": ["Bash(ls)"]}, "model": "opus"}
    assert list(data) == ["theme", "permissions", "model"]                # the user's key order is kept
    assert claude_code.current_model() == ("opus", "settings")
    monkeypatch.setenv("ANTHROPIC_MODEL", "sonnet")
    assert claude_code.current_model() == ("sonnet", "env")
    claude_code.set_model("default")
    assert "model" not in json.loads(settings.read_text())
    with pytest.raises(ValueError):
        claude_code.set_model('opus"; rm -rf')
    settings.write_text("{not json")
    with pytest.raises(ValueError):
        claude_code.set_model("haiku")
    assert settings.read_text() == "{not json"                            # a broken file is never overwritten


def test_catalog_lists_aliases_ids_and_models_seen_in_logs():
    ids = [m.id for m in claude_code.catalog(["claude-opus-4-8", "claude-opus-5-5", "<synthetic>"])]
    assert ids[:5] == ["default", "fable", "opus", "sonnet", "haiku"]
    assert "claude-opus-5-5" in ids and ids.count("claude-opus-5-5") == 1
    assert ids[-1] == "claude-opus-4-8" and "<synthetic>" not in ids


def test_bridge_connects_without_replacing_another_status_line(config, tmp_path):
    settings = config / "settings.json"
    settings.write_text(json.dumps({"statusLine": {"type": "command", "command": "~/.claude/mine.sh"}}))
    bridge = Bridge(tmp_path / "state", config)
    assert bridge.status() == {"connected": False, "other": "~/.claude/mine.sh"}
    with pytest.raises(FileExistsError):
        bridge.connect()
    bridge.connect(replace=True)
    line = json.loads(settings.read_text())["statusLine"]
    assert line["type"] == "command" and line["command"].startswith("powershell -NoProfile -ExecutionPolicy Bypass")
    assert f'"{bridge.script.as_posix()}"' in line["command"] and "\\" not in line["command"]
    assert bridge.status() == {"connected": True, "other": ""}
    assert bridge.script.read_bytes().startswith(b"\xef\xbb\xbf")
    bridge.disconnect()
    assert json.loads(settings.read_text())["statusLine"] == {"type": "command", "command": "~/.claude/mine.sh"}
    assert not bridge.script.exists() and not bridge.saved_path.exists()
    with pytest.raises(FileExistsError):                                  # the restored line is protected again
        bridge.connect()
    settings.write_text("{}")
    bridge.connect()
    bridge.disconnect()
    assert json.loads(settings.read_text()) == {}


@pytest.mark.skipif(not shutil.which("powershell"), reason="needs Windows PowerShell")
def test_status_line_script_saves_limits_and_prints_a_line(config, tmp_path):
    bridge = Bridge(tmp_path / "state", config)
    bridge.connect()
    command = json.loads((config / "settings.json").read_text())["statusLine"]["command"]
    sample = {"model": {"id": "claude-opus-5-5", "display_name": "Opus 5.5"}, "version": "2.1.302",
              "rate_limits": {"five_hour": {"used_percentage": 23.4, "resets_at": 1900000000},
                              "seven_day": {"used_percentage": 41, "resets_at": 1900500000}}}
    run = subprocess.run(["powershell", "-NoProfile", "-Command", command], input=json.dumps(sample).encode(),
                         capture_output=True, timeout=60)
    assert run.returncode == 0 and run.stdout.decode().strip() == "Opus 5.5 | 5h 23% | 7d 41%"
    saved = bridge.read()
    assert saved["rate_limits"]["five_hour"]["used_percentage"] == 23.4 and saved["rate_limits_at"]
    # an update without rate_limits (before the session's first answer) keeps the last known limits
    run = subprocess.run(["powershell", "-NoProfile", "-Command", command],
                         input=json.dumps({"model": {"display_name": "Haiku 5.5"}}).encode(),
                         capture_output=True, timeout=60)
    assert run.returncode == 0 and run.stdout.decode().strip() == "Haiku 5.5"
    windows = claude_code.limit_windows(bridge.read())
    assert [(w.key, w.used_percent, w.resets_at) for w in windows] == [("5h", 23.4, 1900000000.0),
                                                                       ("week", 41.0, 1900500000.0)]


def _line(ts: float, model: str, msg: str, req: str, out: int, **usage) -> str:
    stamp = datetime.fromtimestamp(ts, UTC).isoformat().replace("+00:00", "Z")
    return json.dumps({"type": "assistant", "timestamp": stamp, "requestId": req, "uuid": f"{msg}-{out}",
                       "message": {"id": msg, "model": model, "role": "assistant", "content": [],
                                   "usage": {"input_tokens": 10, "output_tokens": out,
                                             "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 5000,
                                             "cache_creation": {"ephemeral_1h_input_tokens": 1000,
                                                                "ephemeral_5m_input_tokens": 0}, **usage}}})


def test_log_scanner_counts_each_answer_once_and_buckets_by_time(tmp_path):
    now = time.time()
    session = tmp_path / "projects" / "D--Dev" / "s1.jsonl"
    sub = tmp_path / "projects" / "D--Dev" / "s1" / "subagents" / "agent-1.jsonl"
    sub.parent.mkdir(parents=True)
    session.write_text("\n".join([
        _line(now - 60, "claude-opus-5-5", "m1", "r1", 100),
        _line(now - 60, "claude-opus-5-5", "m1", "r1", 100),            # same answer, second content block
        _line(now - 3 * 86400, "claude-fable-5-2", "m2", "r2", 50),
        _line(now - 30 * 86400, "claude-opus-5-5", "m3", "r3", 999),     # too old
        json.dumps({"type": "user", "message": {"content": "hi"}}),
        "not json",
        _line(now - 60, "<synthetic>", "m4", "r4", 1),
    ]) + "\n")
    sub.write_text(_line(now - 120, "claude-haiku-5-5", "m5", "r5", 7) + "\n")
    scanner = LogScanner(tmp_path / "projects")
    result = scanner.scan(now)
    assert result["files"] == 2
    five = {r["model"]: r for r in result["5h"]}
    assert set(five) == {"claude-opus-5-5", "claude-haiku-5-5"}
    opus = five["claude-opus-5-5"]
    assert opus["requests"] == 1 and opus["output"] == 100 and opus["cache_read"] == 5000
    # 10 in x $4 + 100 out x $20 + 1000 1h-cache writes x $8 + 5000 cache reads x $0.20, per 1M
    assert opus["cost"] == pytest.approx((10 * 4 + 100 * 20 + 1000 * 8 + 5000 * 0.2) / 1e6, abs=1e-4)
    assert {r["model"] for r in result["7d"]} == {"claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2"}
    # unchanged files come from the cache; a deleted file drops out
    sub.unlink()
    assert {r["model"] for r in scanner.scan(now)["7d"]} == {"claude-opus-5-5", "claude-fable-5-2"}


async def test_server_reports_claude_code_models_and_usage(harness, config, monkeypatch):
    (config / "settings.json").write_text(json.dumps({"model": "sonnet"}))
    server = install(harness)
    server.claude_code = Bridge(harness.paths.state, config)
    server.claude_code_logs = LogScanner(config / "projects")
    listed = await server.model_catalog("claude-code")
    assert listed["current"] == "sonnet" and listed["where"] == "settings"
    assert {"default", "opus", "claude-opus-5-5"} <= {m["id"] for m in listed["models"]}
    assert await server.claude_code_set_model("haiku") == "haiku"
    assert json.loads((config / "settings.json").read_text())["model"] == "haiku"
    result = await server.plan_usage("claude-code")
    assert result["provider"] == "claude-code" and result["windows"] == []
    assert result["extra"]["bridge"] == {"connected": False, "other": ""}
    assert result["extra"]["tokens"]["files"] == 0 and not result["dictator"]["active"]
    status = await server.claude_code_connect()
    assert status["connected"]
    (harness.paths.state / "claude-code-limits.json").write_text(json.dumps(
        {"rate_limits": {"five_hour": {"used_percentage": 12, "resets_at": 1900000000}}, "rate_limits_at": 5}))
    result = await server.plan_usage("claude-code")
    assert result["source"] == "statusline" and result["windows"][0]["key"] == "5h"
    assert result["extra"]["limits_at"] == 5
    assert not (await server.claude_code_disconnect())["connected"]
    monkeypatch.setattr(claude_code, "find_cli", lambda: None)
    status = await server.claude_code_status()
    assert status["installed"] is False and status["model"] == "haiku" and status["docs"].startswith("https://")


@pytest.mark.skipif(not shutil.which("powershell"), reason="needs Windows PowerShell")
def test_status_line_script_handles_a_non_ascii_profile_path(tmp_path, monkeypatch):
    config = tmp_path / "Пользователь" / ".claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    bridge = Bridge(tmp_path / "Foydalanuvchi o'z" / "state", config)
    bridge.connect()
    assert bridge.script.read_bytes().startswith(b"\xef\xbb\xbf")         # UTF-8 BOM for Windows PowerShell 5.1
    command = json.loads((config / "settings.json").read_text("utf-8"))["statusLine"]["command"]
    sample = {"model": {"display_name": "Opus 5.5"},
              "rate_limits": {"five_hour": {"used_percentage": 42, "resets_at": 4102444800}}}
    run = subprocess.run(["powershell", "-NoProfile", "-Command", command], input=json.dumps(sample).encode(),
                         capture_output=True, timeout=60)
    assert run.returncode == 0 and run.stdout.decode().strip() == "Opus 5.5 | 5h 42%"
    assert bridge.read()["rate_limits"]["five_hour"]["used_percentage"] == 42


def test_odd_status_lines_and_expired_limits(config, tmp_path):
    (config / "settings.json").write_text(json.dumps({"statusLine": {"type": "command"}}))
    bridge = Bridge(tmp_path / "state", config)
    status = bridge.status()
    assert not status["connected"] and status["other"]                   # shown, so "Replace" is offered
    bridge.connect(replace=True)
    assert bridge.saved_path.parent == config                             # the backup lives beside Claude Code's files
    bridge.disconnect()
    assert json.loads((config / "settings.json").read_text())["statusLine"] == {"type": "command"}
    saved = {"rate_limits": {"five_hour": {"used_percentage": 95, "resets_at": 1000},
                             "seven_day": {"used_percentage": 40, "resets_at": 5000}}}
    assert [w.key for w in claude_code.limit_windows(saved, now=2000)] == ["week"]


def test_settings_are_written_through_a_link(config, tmp_path):
    real = tmp_path / "dotfiles" / "settings.json"
    real.parent.mkdir()
    real.write_text(json.dumps({"theme": "dark"}))
    link = config / "settings.json"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("creating symlinks needs Developer Mode or admin rights on Windows")
    claude_code.set_model("sonnet")
    assert link.is_symlink() and json.loads(real.read_text()) == {"theme": "dark", "model": "sonnet"}
    assert not list(config.glob(".*.tmp")) and not list(real.parent.glob(".*.tmp"))
