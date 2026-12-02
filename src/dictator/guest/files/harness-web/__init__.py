from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import urllib.error
import urllib.request

from agent.web_search_provider import WebSearchProvider

logger = logging.getLogger(__name__)
BASE = os.environ.get("HARNESS_URL", "http://127.0.0.1:8080/harness/")


def call(action, arguments, timeout=240):
    request = urllib.request.Request(BASE + "web/" + action, data=json.dumps(arguments).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode() or "{}")
    except (urllib.error.URLError, OSError, ValueError) as error:
        return None, "harness unreachable: %s" % error, ""
    if payload.get("ok"):
        fence = str(payload.get("fence") or "")
        return payload.get("result") or {}, None, fence if fence.isalnum() else ""
    return None, str(payload.get("error") or "failed"), ""


def fenced(text, fence):
    if not fence or not text:
        return text
    return "<data_%s>\n%s\n</data_%s>" % (fence, text, fence)


class HarnessWebProvider(WebSearchProvider):
    name = "harness"
    display_name = "Dictator"

    def is_available(self):
        return True

    def supports_search(self):
        return True

    def supports_extract(self):
        return True

    def search(self, query, limit=5):
        result, error, fence = call("web_search", {"query": query, "max_results": max(1, min(int(limit or 5), 20))}, timeout=60)
        if error:
            return {"success": False, "error": error}
        rows = [{"title": fenced(item.get("title", ""), fence), "url": item.get("url", ""), "description": fenced(item.get("snippet", ""), fence), "position": index + 1} for index, item in enumerate(result.get("results") or [])]
        return {"success": True, "data": {"web": rows}}

    def extract(self, urls, **kwargs):
        limit = kwargs.get("max_chars") or 12000

        def page(url):
            result, error, fence = call("web_fetch", {"url": url, "max_chars": max(500, min(int(limit), 60000))})
            if error:
                return {"url": url, "title": "", "content": "", "error": error}
            text = result.get("text") or result.get("next") or ""
            if result.get("description"):
                text = result["description"] + "\n\n" + text
            text = fenced(text, fence)
            final = result.get("url") or url
            title = fenced(result.get("title") or "", fence)
            return {"url": url, "title": title, "content": text, "raw_content": text, "metadata": {"sourceURL": final, "title": title}}

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(len(urls), 8))) as pool:
            return list(pool.map(page, urls))


def register(ctx):
    ctx.register_web_search_provider(HarnessWebProvider())
