"""Deep memory on this PC: the URL appears only while Hindsight is healthy, its env points at the proxy with its own
token, and the proxy accepts that token on /llm/ only."""
from __future__ import annotations

from types import SimpleNamespace

from dictator.core.harness import Harness
from dictator.core.paths import Paths
from dictator.memory.local_hindsight import LocalHindsight, free_port


def _harness(tmp_path):
    h = Harness(Paths(tmp_path / "dictator"))
    h.components["proxy"] = SimpleNamespace(port=43210, llm_tokens=set())
    return h


def test_url_only_while_running(tmp_path):
    local = LocalHindsight(_harness(tmp_path))
    local.port = 18888
    assert local.url() is None
    local.state = "running"
    assert local.url() == "http://127.0.0.1:18888"
    local.state = "failed"
    assert local.url() is None


def test_env_uses_the_proxy_and_its_own_token(tmp_path):
    h = _harness(tmp_path)
    local = LocalHindsight(h)
    local.port = 18888
    env = local._env()
    assert env["HINDSIGHT_API_LLM_BASE_URL"] == "http://127.0.0.1:43210/llm/v1"
    assert env["HINDSIGHT_API_LLM_API_KEY"] == local.token and local.token in h.components["proxy"].llm_tokens
    assert env["HINDSIGHT_API_DATABASE_URL"] == f"pg0://{local.pg_name}"
    assert env["PYTHONUTF8"] == "1" and env["HINDSIGHT_API_HOST"] == "127.0.0.1"
    assert env["HINDSIGHT_API_EMBEDDINGS_PROVIDER"] == "onnx"


def test_each_data_folder_gets_its_own_postgres(tmp_path):
    a = LocalHindsight(_harness(tmp_path / "a"))
    b = LocalHindsight(_harness(tmp_path / "b"))
    assert a.pg_name != b.pg_name and a.pg_name.startswith("dictator-memory-")


def test_not_installed_and_free_port(tmp_path):
    local = LocalHindsight(_harness(tmp_path))
    assert not local.installed()
    assert 0 < free_port() < 65536


def test_proxy_accepts_the_hindsight_token_on_llm_only(tmp_path):
    from dictator.proxy.server import ProxyServer

    server = ProxyServer(Harness(Paths(tmp_path / "p")))
    server.llm_tokens.add("hs-token")

    def req(path, token):
        return SimpleNamespace(path=path, headers={"Authorization": f"Bearer {token}"})

    assert server._authorized(req("/llm/v1/chat/completions", "hs-token"), root=False)
    assert not server._authorized(req("/harness/tools", "hs-token"), root=False)
    assert not server._authorized(req("/llm/v1/chat/completions", "other"), root=False)
