import json
import os
import sys


def description(text, name):
    for line in text.splitlines():
        line = line.strip().lstrip("#").strip()
        if line and not line.startswith("```"):
            return line[:200]
    return "How to work with %s." % name


def repaired(text, name):
    body = text.lstrip("﻿")
    stripped = body.lstrip()
    if stripped.startswith("---"):
        rest = stripped[3:]
        if "\n---" in rest:
            return None
    header = "---\nname: %s\ndescription: %s\n---\n\n" % (name, json.dumps(description(body, name), ensure_ascii=False))
    return header + body.lstrip("\n")


def main(root):
    root = os.path.expanduser(root)
    if not os.path.isdir(root):
        return
    for folder, _, files in os.walk(root):
        if "SKILL.md" not in files:
            continue
        path = os.path.join(folder, "SKILL.md")
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError):
            continue
        name = os.path.basename(folder)
        fixed = repaired(text, name)
        if fixed is None:
            continue
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            handle.write(fixed)
        os.replace(path + ".tmp", path)
        print("skills: added the missing front matter to %s" % name)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "~/.hermes/skills")
