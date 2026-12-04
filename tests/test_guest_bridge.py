"""harness_mcp.py (the agent-side MCP bridge): how a file reaches Telegram send_file — inline up to 40 MB, by path
beyond that or when it is on the user's PC."""

from __future__ import annotations

import base64
import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import dictator.guest

BRIDGE = Path(dictator.guest.__file__).parent / "files" / "harness_mcp.py"


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["harness_mcp.py", "telegram"])
    spec = importlib.util.spec_from_file_location("harness_mcp_under_test", BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.FILE_LIMIT = 10
    return module


def in_container(bridge):
    """The agent in its Linux container (docker mode), not on the PC."""
    bridge.os = SimpleNamespace(path=os.path, name="posix")


def test_small_files_go_inline(bridge, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"hello")
    result, problem = bridge.attach_file({"path": str(f), "name": "x"}, by_path=True)
    assert problem is None and base64.b64decode(result["data"]) == b"hello" and result["name"] == "a.txt"


def test_big_files_go_by_path_on_the_pc(bridge, tmp_path):
    f = tmp_path / "kino.mp4"
    f.write_bytes(b"v" * 100)
    bridge.os = SimpleNamespace(path=os.path, name="nt")                  # native mode: the agent runs on the PC
    result, problem = bridge.attach_file({"path": str(f), "chat": "@ali"}, by_path=True)
    assert problem is None and "data" not in result
    assert result["path"] == os.path.realpath(f) and result["name"] == "kino.mp4" and result["chat"] == "@ali"
    assert bridge.attach_file({"path": str(f)})[1] == "files are at most 40 MB"   # other tools: still inline only


def test_in_the_container_a_windows_path_goes_to_dictator(bridge, tmp_path):
    in_container(bridge)
    result, problem = bridge.attach_file({"path": "C:\\Users\\me\\Videos\\Kino 1.mp4", "chat": "@ali"}, by_path=True)
    assert problem is None and result["path"] == "C:\\Users\\me\\Videos\\Kino 1.mp4" and result["name"] == "Kino 1.mp4"
    assert "data" not in result
    assert bridge.attach_file({"path": "C:/x.png"})[1].startswith("no file at")   # only send_file takes PC paths
    assert bridge.attach_file({"path": "/root/none.bin"}, by_path=True)[1].startswith("no file at")
    big = tmp_path / "big.bin"
    big.write_bytes(b"0" * 100)
    result, problem = bridge.attach_file({"path": str(big)}, by_path=True)
    assert result is None and "Windows path" in problem


def test_windows_path_shapes(bridge):
    assert bridge.windows_path("C:\\a") and bridge.windows_path("d:/a")
    assert not bridge.windows_path("/root/a") and not bridge.windows_path("C:") and not bridge.windows_path("~/a")
