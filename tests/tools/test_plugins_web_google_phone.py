import asyncio
import base64
import json

import httpx
import pytest

from dictator.tools.gmail import GmailService, GoogleAuth, body_text
from dictator.tools.kit import ToolFailure
from dictator.tools.phone import PhoneService
from dictator.tools.plugins import links, resolve
from dictator.tools.plugins.manifest import BUNDLED, MAC_ONLY, ManifestError, PluginCommand, load_folder, parse, split
from dictator.tools.web import WebService, bing_results, ddg_results, is_public_ip, page_text, telegram_post

# ---------------------------------------------------------------- plugin files

SAMPLE = """
---
id: Notes
name: Notes
summary: "Find notes"
secrets:
  NOTES_TOKEN: Get it at notes.example.com/settings/tokens
commands:
  /notes: Find my notes about {args}
---
# Notes

Use `notes search`.

## Setup

```bash setup
echo hi > ~/.local/bin/notes
```
"""


def test_manifest_parse_and_roundtrip():
    m = parse(SAMPLE.replace("\n", "\r\n"))
    assert (m.id, m.name, m.summary, m.kind) == ("notes", "Notes", "Find notes", "vm")
    assert m.secrets[0].name == "NOTES_TOKEN" and m.commands[0].name == "notes"
    assert m.setup == "echo hi > ~/.local/bin/notes" and m.guide == "# Notes\n\nUse `notes search`."
    again = parse(m.markdown)
    assert again == m
    assert PluginCommand("w", "Weather for {args}").expand(" Tashkent ") == "Weather for Tashkent"
    assert PluginCommand("w", "Weather").expand("Tashkent") == "Weather\n\nTashkent"
    assert split('npx -y "my server" \'a b\'') == ["npx", "-y", "my server", "a b"]


@pytest.mark.parametrize("text,error", [
    ("no front matter", "front matter"),
    ("---\nid: x\nname: X\n---\n", "guide is required"),
    ("---\nid: Bad_Id!\nname: X\n---\nguide", "id must be"),
    ("---\nid: x\nname: X\nkind: mcp\n---\nguide", "needs command"),
    ("---\nid: x\nname: X\nsecrets:\n  bad: y\n---\nguide", "environment variable"),
    ("---\nid: x\nname: X\ncommands:\n  status: y\n---\nguide", "built-in"),
    ("---\nid: x\nname: X\nfoo:\n  bar: y\n---\nguide", "unexpected nested key"),
    ("---\nid: x\nname X\n---\nguide", "needs key: value"),
])
def test_manifest_errors(text, error):
    with pytest.raises(ManifestError, match=error):
        parse(text)


def test_all_bundled_plugins_parse_and_roundtrip():
    loaded = load_folder(BUNDLED)
    ids = {m.id for _p, m in loaded}
    assert len(loaded) == 28 and MAC_ONLY <= ids and {"github", "weather", "telegram-miniapp"} <= ids
    for _path, manifest in loaded:
        assert parse(manifest.markdown) == manifest
        assert "\r" not in manifest.setup


def test_connect_resolver():
    candidates = [("gmail", "Gmail", "Mail over IMAP"), ("github", "GitHub", "Repos and issues"),
                  ("notion", "Notion", "Pages"), ("weather", "Weather", "Forecasts")]
    assert resolve("connect my Google Mail please", candidates) == "gmail"
    assert resolve("use git hub", candidates) == "github"
    assert resolve("hook up notion", candidates) == "notion"
    assert resolve("the forecast app", candidates) == "weather"
    assert resolve("my account", candidates) is None
    assert links("Create one at github.com/settings/tokens (classic).") == ["https://github.com/settings/tokens"]


async def test_install_needs_approval_in_native_mode(stack, harness, make_ctx):
    plugins = stack["plugins"]
    harness.desk.answer = "declined"
    declined = await plugins.call("install_plugin", {"id": "weather"}, make_ctx())
    assert declined.ok and "setup" not in declined.result and declined.result["declined"]
    assert harness.desk.asked[-1].kind == "plugin-setup" and "weather" in harness.desk.asked[-1].text.lower()
    harness.desk.answer = "approved"
    approved = await plugins.call("install_plugin", {"id": "weather"}, make_ctx())
    assert approved.result["setup"] and approved.result["guide"] and approved.result["kind"] == "vm"
    reported = await plugins.call("plugin_installed", {"id": "weather", "ok": True}, make_ctx())
    assert reported.result["installed"] is True
    assert harness.components["plugins"].is_installed("weather")


async def test_docker_mode_skips_the_setup_approval(stack, harness, make_ctx):
    harness.config_store.set(runMode="docker")
    harness.desk.answer = "declined"
    result = await stack["plugins"].call("install_plugin", {"id": "weather"}, make_ctx())
    assert result.result.get("setup") and not harness.desk.asked


async def test_removed_while_installing_stays_removed(stack, harness, make_ctx):
    plugins = stack["plugins"]
    await plugins.call("install_plugin", {"id": "pdf"}, make_ctx())
    await plugins.call("remove_plugin", {"id": "pdf"}, make_ctx())
    result = await plugins.call("plugin_installed", {"id": "pdf", "ok": True}, make_ctx())
    assert result.result["installed"] is False and not harness.components["plugins"].is_installed("pdf")


async def test_connect_opens_key_page_and_requests_secret(stack, harness, make_ctx):
    manager = harness.components["plugins"]
    opened = []
    manager.open_url = opened.append
    shown = []
    harness.components["secret_requests"].listeners.append(shown.append)
    result = await stack["plugins"].call("connect", {"service": "connect my GitHub"}, make_ctx())
    assert result.ok and result.result["id"] == "github" and result.result["waiting_for_keys"] == ["GITHUB_TOKEN"]
    assert opened and opened[0].startswith("https://github.com/")
    await asyncio.sleep(0.05)
    assert shown and shown[0].name == "GITHUB_TOKEN"
    unknown = await stack["plugins"].call("connect", {"service": "my spaceship"}, make_ctx())
    assert not unknown.ok and "create_plugin" in unknown.error
    # a PC preset is really added to the Windows MCP servers now; with nobody to approve it here, it isn't
    mcp = await stack["plugins"].call("connect", {"service": "blender"}, make_ctx())
    assert not mcp.ok and "connected" in mcp.error


async def test_custom_plugin_lifecycle(stack, harness, make_ctx):
    plugins = stack["plugins"]
    created = await plugins.call("create_plugin", {"markdown": SAMPLE}, make_ctx())
    assert created.ok and (harness.paths.home / "plugins" / "notes.md").exists()
    listed = await plugins.call("list_plugins", {}, make_ctx())
    notes = next(p for p in listed.result["plugins"] if p["id"] == "notes")
    assert notes["custom"] and notes["commands"] == ["/notes"]
    exported = await plugins.call("export_plugin", {"id": "notes"}, make_ctx())
    assert parse(exported.result["markdown"]).id == "notes"
    clash = await plugins.call("create_plugin", {"id": "github", "guide": "x"}, make_ctx())
    assert not clash.ok and "built-in" in clash.error
    fields = await plugins.call("create_plugin", {"id": "tiny", "name": "Tiny", "guide": "Use tiny.",
                                                  "secrets": [{"name": "TINY_KEY", "reason": "x"}]}, make_ctx())
    assert fields.ok
    removed = await plugins.call("remove_plugin", {"id": "notes"}, make_ctx())
    assert removed.result["result"] == "deleted" and not (harness.paths.home / "plugins" / "notes.md").exists()


async def test_app_install_through_vm_jobs(stack, harness):
    manager = harness.components["plugins"]
    result = await manager.install_in_vm("weather")
    action, args = harness.components["vm_jobs"].jobs[-1]
    assert action == "plugin_setup" and args["id"] == "weather" and args["setup"]
    assert result["installed"] and manager.is_installed("weather")
    harness.desk.answer = "declined"
    with pytest.raises(ToolFailure):
        await manager.install_in_vm("pdf")


# ---------------------------------------------------------------- web

DDG = """
<div class="result results_links"><a rel="nofollow" class="result__a"
 href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fpage&amp;rut=x">Example <b>Page</b></a>
<a class="result__snippet" href="x">A <b>snippet</b> &amp; more</a></div>
<div class="result result--ad"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Ad</a></div>
"""
BING = '<li class="b_algo"><h2><a href="https://bing.example/x">Bing result</a></h2><p>Bing snippet</p></li>'


def test_search_parsers_and_helpers():
    assert ddg_results(DDG, 5) == [{"title": "Example Page", "url": "https://example.org/page",
                                    "snippet": "A snippet & more"}]
    assert bing_results(BING, 5) == [{"title": "Bing result", "url": "https://bing.example/x",
                                      "snippet": "Bing snippet"}]
    assert not is_public_ip("127.0.0.1") and not is_public_ip("10.1.2.3") and not is_public_ip("::1")
    assert not is_public_ip("169.254.169.254") and not is_public_ip("100.64.0.1") and is_public_ip("8.8.8.8")
    assert telegram_post("https://t.me/durov/123") == "https://t.me/durov/123?embed=1&mode=tme"
    title, text, found = page_text("<html><head><title>T</title><script>x()</script></head><body><h1>Head</h1>"
                                   "<p>One <a href='/a'>link</a></p></body></html>", "https://e.org/")
    assert title == "T" and text == "Head\n\nOne link" and found == [{"url": "https://e.org/a", "text": "link"}]


def _web(harness, handler):
    service = WebService(harness, transport=httpx.MockTransport(handler))

    async def public(url):
        if "internal" in url:
            raise ToolFailure("internal is not a public host")
    service.check = public
    return service


async def test_web_search_falls_back_to_bing(harness, make_ctx):
    def handler(request):
        if "duckduckgo" in request.url.host:
            return httpx.Response(503)
        return httpx.Response(200, text=BING)
    result = await _web(harness, handler).call("web_search", {"query": "x"}, make_ctx())
    assert result.ok and result.fence and result.result["results"][0]["title"] == "Bing result"


async def test_web_search_backend_is_pluggable(harness, make_ctx):
    async def backend(query, limit, region):
        return [{"title": query, "url": "https://x", "snippet": ""}]
    harness.components["web_search_backend"] = backend
    result = await WebService(harness).call("web_search", {"query": "plugged"}, make_ctx())
    assert result.result["results"][0]["title"] == "plugged"


async def test_web_fetch_pages_and_redirects(harness, make_ctx):
    def handler(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "https://other.example/page"})
        if request.url.path == "/inside":
            return httpx.Response(302, headers={"location": "http://internal.example/secret"})
        if request.url.path == "/file":
            return httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf",
                                                                 "content-disposition": 'attachment; filename="r.pdf"'})
        return httpx.Response(200, text="<title>Page</title><p>" + "word " * 400 + "</p>",
                              headers={"content-type": "text/html"})
    web = _web(harness, handler)
    page = await web.call("web_fetch", {"url": "e.org/start", "max_chars": 500}, make_ctx())
    assert page.ok and page.result["url"] == "https://other.example/page" and page.result["next_offset"] == 500
    assert page.fence and len(page.result["text"]) == 500
    tainted = await web.call("web_fetch", {"url": "https://e.org/start"}, make_ctx(tainted=True))
    assert not tainted.ok and "redirects to other.example" in tainted.error
    private = await web.call("web_fetch", {"url": "https://e.org/inside"}, make_ctx())
    assert not private.ok and "public" in private.error
    pdf = await web.call("web_fetch", {"url": "https://e.org/file"}, make_ctx())
    assert not pdf.ok and "web_download" in pdf.error
    download = await web.call("web_download", {"url": "https://e.org/file"}, make_ctx())
    assert download.result["name"] == "r.pdf" and base64.b64decode(download.result["data"]) == b"%PDF"


# ---------------------------------------------------------------- gmail

def _b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def test_gmail_body_text():
    payload = {"mimeType": "multipart/mixed", "parts": [
        {"mimeType": "text/html", "body": {"data": _b64("<p>Hello <b>there</b></p>")}},
        {"mimeType": "application/pdf", "filename": "invoice.pdf", "body": {}}]}
    assert body_text(payload) == ("Hello there", ["invoice.pdf"])


async def test_gmail_send_needs_confirmation(harness, make_ctx, monkeypatch):
    monkeypatch.setenv("AGENT_HARNESS_GOOGLE_CLIENT_ID", "cid")
    harness.secrets.set("google-gmail", json.dumps({"email": "me@x", "refreshToken": "r", "accessToken": "a",
                                                    "expiresAt": 9e12}))
    sent = []

    def handler(request):
        if request.url.path.endswith("/messages/send"):
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"id": "m1", "threadId": "t1"})
        return httpx.Response(404)
    service = GmailService(harness, GoogleAuth(harness), transport=httpx.MockTransport(handler))
    assert service.available()
    harness.desk.answer = "declined"
    refused = await service.call("send", {"to": "a@b.c", "subject": "Hi", "body": "Hello"}, make_ctx())
    assert not refused.ok and not sent and harness.desk.asked[-1].kind == "gmail-send"
    harness.desk.answer = "approved"
    ok = await service.call("send", {"to": "a@b.c", "subject": "Hi", "body": "Hello"}, make_ctx())
    assert ok.result["sent"] and b"Subject: Hi" in base64.urlsafe_b64decode(sent[0]["raw"])


async def test_gmail_token_refresh(harness, monkeypatch):
    monkeypatch.setenv("AGENT_HARNESS_GOOGLE_CLIENT_ID", "cid")
    harness.secrets.set("google-gmail", json.dumps({"refreshToken": "r", "accessToken": "old", "expiresAt": 0}))
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"access_token": "new", "expires_in": 3600}))
    auth = GoogleAuth(harness, transport=transport)
    assert await auth.access_token() == "new"
    assert json.loads(harness.secrets.get("google-gmail"))["accessToken"] == "new"


# ---------------------------------------------------------------- phone

async def test_phone_call_flow(harness, make_ctx):
    harness.secrets.set("bland-api-key", "key")
    polls = iter([{"status": "in-progress"}, {"status": "completed", "call_length": 1.5, "summary": "Booked",
                                              "concatenated_transcript": "AI: hello"}])

    def handler(request):
        assert request.headers["authorization"] == "key"
        if request.method == "POST" and request.url.path == "/v1/calls":
            body = json.loads(request.content)
            assert "AI assistant" in body["task"] and body["phone_number"] == "+998901234567"
            return httpx.Response(200, json={"call_id": "c1"})
        return httpx.Response(200, json=next(polls))
    phone = PhoneService(harness, transport=httpx.MockTransport(handler))

    async def no_sleep(_s):
        return None
    phone.sleep = no_sleep
    result = await phone.call("call", {"to": "+998 90 123 45 67", "goal": "Book a table for 2"}, make_ctx())
    assert result.ok and result.result["status"] == "completed" and result.result["summary"] == "Booked"
    assert harness.desk.asked[-1].kind == "phone-call"
    calls = phone.settings.value["calls"]
    assert calls[0]["status"] == "completed" and calls[0]["goal"].startswith("Book a table")
