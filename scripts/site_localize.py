"""Publish the EN template and its two static translations.

Run after site_release.py so each locale inherits the same direct installer link.
    python scripts/site_localize.py site
"""
from __future__ import annotations

import argparse
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path

ORIGIN = "https://diktator.uz"
REPO = "https://github.com/sarvarbekabdupattoyev/dictator-win"
LOCALES = {"en": ("/", "en_US"), "uz": ("/uz/", "uz_UZ"), "ru": ("/ru/", "ru_RU")}
UI_STRINGS = ("m.dic.typed", "ui.copy", "ui.copied", "ui.mb")
SOFTWARE_SCHEMA = re.compile(r'(id="software-schema">)[^<]*(</script>)')


class Translation(HTMLParser):
    """Find translated nodes while preserving the original markup elsewhere."""

    def __init__(self, source: str, strings: dict[str, str]):
        super().__init__(convert_charrefs=False)
        self.strings = strings
        self.line_starts = [0, *(match.end() for match in re.finditer("\n", source))]
        self.patches: list[tuple[int, int, str]] = []
        self.body: tuple[str, int, str] | None = None
        self.depth = 0
        self.feed(source)
        self.close()
        if self.body is not None:
            raise ValueError(f"Unclosed translated tag: {self.body[0]}")

    def source_offset(self) -> int:
        line, column = self.getpos()
        return self.line_starts[line - 1] + column

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        offset = self.source_offset()
        markup = self.get_starttag_text()
        end = offset + len(markup)
        if attr_key := values.get("data-i-attr"):
            attr, key = attr_key.split(":", 1)
            if key in self.strings:
                value = html.escape(self.strings[key], quote=True)
                updated, count = re.subn(rf'(\s{re.escape(attr)}=")[^"]*(")', lambda m: m[1] + value + m[2], markup)
                if count != 1:
                    raise ValueError(f"Expected one {attr} attribute for {key}")
                self.patches.append((offset, end, updated))
        key = values.get("data-i")
        if key is not None and key in self.strings:
            if self.body is not None:
                raise ValueError(f"Nested translation: {key}")
            self.body = (tag, end, self.strings[key])
            self.depth = 1
        elif self.body is not None and tag == self.body[0]:
            self.depth += 1

    def handle_endtag(self, tag: str) -> None:
        if self.body is None or tag != self.body[0]:
            return
        self.depth -= 1
        if not self.depth:
            _, start, translated = self.body
            self.patches.append((start, self.source_offset(), translated))
            self.body = None

    def apply(self, source: str) -> str:
        for start, end, replacement in sorted(self.patches, reverse=True):
            source = source[:start] + replacement + source[end:]
        return source


def schema(lang: str, path: str, description: str) -> str:
    app = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "@id": f"{ORIGIN}/#dictator",
        "name": "Dictator for Windows",
        "url": ORIGIN + path,
        "mainEntityOfPage": ORIGIN + path,
        "description": description,
        "inLanguage": lang,
        "applicationCategory": "UtilitiesApplication",
        "operatingSystem": "Windows 10 (1809+), Windows 11 (64-bit)",
        "isAccessibleForFree": True,
        "offers": {"@type": "Offer", "price": 0, "priceCurrency": "USD"},
        "license": f"{REPO}/blob/main/LICENSE",
        "sameAs": REPO,
        "image": f"{ORIGIN}/assets/og.png",
        "screenshot": f"{ORIGIN}/assets/memory-graph.webp",
        "downloadUrl": f"{REPO}/releases/latest",
    }
    return json.dumps(app, ensure_ascii=False, indent=2).replace("<", r"\u003c")


def render(source: str, lang: str, strings: dict[str, str]) -> str:
    path, locale = LOCALES[lang]
    page = Translation(source, strings).apply(source)
    page = page.replace('<html lang="en">', f'<html lang="{lang}">')
    page = page.replace(f'rel="canonical" href="{ORIGIN}/"', f'rel="canonical" href="{ORIGIN}{path}"')
    page = page.replace(f'property="og:url" content="{ORIGIN}/"', f'property="og:url" content="{ORIGIN}{path}"')
    page = page.replace('property="og:locale" content="en_US"', f'property="og:locale" content="{locale}"')
    page = page.replace('id="lang-code">EN<', f'id="lang-code">{lang.upper()}<')
    page = page.replace('hreflang="en" aria-current="page">', 'hreflang="en">')
    page = page.replace(f'<a href="{path}" lang="{lang}" hreflang="{lang}">',
                        f'<a href="{path}" lang="{lang}" hreflang="{lang}" aria-current="page">')
    if strings:
        payload = json.dumps({key: strings[key] for key in UI_STRINGS}, ensure_ascii=False).replace("<", r"\u003c")
        page = re.sub(r'(id="ui-strings">)[^<]*', lambda match: match[1] + payload, page)
    description = re.search(r'<meta name="description"[^>]* content="([^"]*)">', page)
    if description is None:
        raise ValueError("Missing site description")
    payload = schema(lang, path, html.unescape(description[1]))
    return SOFTWARE_SCHEMA.sub(lambda match: f"{match[1]}\n{payload}\n{match[2]}", page)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    site = parser.parse_args().site
    source = (site / "index.html").read_text(encoding="utf-8")
    strings = json.loads((site / "i18n.json").read_text(encoding="utf-8"))
    for lang, (path, _) in LOCALES.items():
        directory = site / path.strip("/")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "index.html").write_text(render(source, lang, strings.get(lang, {})), encoding="utf-8")


if __name__ == "__main__":
    main()
