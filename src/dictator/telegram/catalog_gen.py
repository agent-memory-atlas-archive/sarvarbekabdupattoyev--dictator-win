"""Developer tool: pull tool titles and subtitles out of the upstream Swift sources.

Upstream's `telegram-tools.json` lives in the Telegram-for-macOS checkout, not in the Dictator repo, so the port
rebuilds the catalog (study 03 §3): argument shapes, rules and groups are written by hand in `catalog_spec.py`;
titles and subtitles (English, Russian) come from `Sources/HarnessCore/Resources/<lang>.lproj/Localizable.strings`
through this script. Uzbek titles are kept by hand in `data/titles_uz.json`.

    uv run python -m dictator.telegram.catalog_gen D:/Dev/harness/upstream-dictator
    uv run python -m dictator.telegram.catalog_gen --export telegram-tools.json   # upstream-shaped catalog

Writes `src/dictator/telegram/data/titles.json`:
    {"groups": {id: {"en": title, "ru": title}}, "tools": {name: {"en": {title, subtitle}, "ru": {...}}}}
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

DATA = Path(__file__).with_name("data")
LANGS = ("en", "ru")
_LINE = re.compile(r'^"(telegram\.(?:tool|group)\.[^"]+)"\s*=\s*"((?:[^"\\]|\\.)*)";\s*$')


def parse_strings(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _LINE.match(line.strip())
        if m:
            out[m.group(1)] = json.loads('"' + m.group(2) + '"')
    return out


def extract(upstream: Path) -> dict:
    groups: dict[str, dict[str, str]] = {}
    tools: dict[str, dict[str, dict[str, str]]] = {}
    order: list[str] = []
    for lang in LANGS:
        strings = parse_strings(upstream / "Sources/HarnessCore/Resources" / f"{lang}.lproj" / "Localizable.strings")
        for key, value in strings.items():
            parts = key.split(".")
            if parts[1] == "group" and len(parts) == 3:
                groups.setdefault(parts[2], {})[lang] = value
            elif parts[1] == "tool" and len(parts) == 4 and parts[3] in ("title", "subtitle"):
                name = parts[2]
                if lang == "en" and name not in tools:
                    order.append(name)
                tools.setdefault(name, {}).setdefault(lang, {})[parts[3]] = value
    return {"groups": groups, "tools": {name: tools[name] for name in order}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("upstream", nargs="?", help="path to the upstream Dictator checkout")
    ap.add_argument("--export", metavar="FILE", help="write the merged catalog in upstream telegram-tools.json shape")
    args = ap.parse_args(argv)
    if args.upstream:
        data = extract(Path(args.upstream))
        DATA.mkdir(exist_ok=True)
        (DATA / "titles.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
        )
        print(f"{len(data['tools'])} tools, {len(data['groups'])} groups -> {DATA / 'titles.json'}", file=sys.stderr)
    if args.export:
        from .catalog import CATALOG

        Path(args.export).write_text(
            json.dumps(CATALOG.export(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
        )
        print(f"{len(CATALOG.tools)} tools -> {args.export}", file=sys.stderr)
    if not (args.upstream or args.export):
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
