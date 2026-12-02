#!/opt/harness-search/bin/python
import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import zipfile

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

import numpy

MODEL_FILE = "/opt/harness-search/model"
CACHE = "/opt/harness-search/models"
DATABASE = os.path.expanduser("~/.harness/search/index.sqlite")
TEXT = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini", ".log", ".html", ".htm", ".xml",
        ".py", ".js", ".ts", ".tsx", ".jsx", ".swift", ".go", ".rs", ".java", ".kt", ".c", ".h", ".cpp", ".m", ".sh", ".sql", ".tex", ".srt", ".vtt", ".eml"}
DOCUMENTS = {".pdf", ".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp", ".epub"}
SKIP = {"node_modules", "__pycache__", "venv", "site-packages", "dist", "build"}
LARGEST = 30 * 1024 * 1024
SIZE = 1200
OVERLAP = 150


def connect():
    os.makedirs(os.path.dirname(DATABASE), exist_ok=True)
    database = sqlite3.connect(DATABASE)
    database.execute("create table if not exists files (path text primary key, mtime real, size integer)")
    database.execute("create table if not exists chunks (id integer primary key, path text, page integer, start integer, body text, vector blob)")
    database.execute("create index if not exists chunks_path on chunks(path)")
    database.execute("create table if not exists roots (path text primary key)")
    return database


def embedder():
    from fastembed import TextEmbedding
    name = open(MODEL_FILE).read().strip()
    try:
        return TextEmbedding(model_name=name, cache_dir=CACHE, local_files_only=True)
    except TypeError:
        return TextEmbedding(model_name=name, cache_dir=CACHE)


def strip_tags(markup):
    markup = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", markup)
    markup = re.sub(r"(?i)</(w:p|a:p|p|div|li|tr|h[1-6]|text:p|br)\s*>", "\n", markup)
    markup = re.sub(r"<[^>]+>", " ", markup)
    for entity, char in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'"), ("&nbsp;", " ")):
        markup = markup.replace(entity, char)
    return markup


def extract(path, extension):
    if extension in TEXT:
        with open(path, "rb") as handle:
            text = handle.read(LARGEST).decode("utf-8", "ignore")
        return strip_tags(text) if extension in (".html", ".htm", ".xml") else text
    if extension == ".pdf":
        return subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, timeout=180).stdout.decode("utf-8", "ignore")
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if extension == ".docx":
            members = [n for n in names if n == "word/document.xml"]
        elif extension == ".pptx":
            members = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
        elif extension == ".xlsx":
            members = [n for n in names if n == "xl/sharedStrings.xml" or n.startswith("xl/worksheets/sheet")]
        elif extension == ".epub":
            members = [n for n in names if n.endswith((".xhtml", ".html", ".htm"))]
        else:
            members = [n for n in names if n == "content.xml"]
        return "\f".join(strip_tags(archive.read(n).decode("utf-8", "ignore")) for n in members)


def chunks(text):
    text = re.sub(r"[ \t]+", " ", text)
    result = []
    start = 0
    while start < len(text) and len(result) < 3000:
        end = min(len(text), start + SIZE)
        if end < len(text):
            space = text.rfind(" ", start + SIZE // 2, end)
            end = space if space > 0 else end
        body = text[start:end].strip()
        if len(body) > 20:
            result.append((text.count("\f", 0, start) + 1, start, body))
        if end >= len(text):
            break
        start = max(end - OVERLAP, start + 1)
    return result


def walk(root):
    for folder, folders, files in os.walk(root):
        folders[:] = [f for f in folders if not f.startswith(".") and f not in SKIP]
        for name in files:
            extension = os.path.splitext(name)[1].lower()
            if not name.startswith(".") and (extension in TEXT or extension in DOCUMENTS):
                yield os.path.join(folder, name), extension


def index(arguments):
    database = connect()
    roots = [os.path.realpath(os.path.expanduser(p)) for p in arguments.folders]
    for root in roots:
        if not os.path.isdir(root):
            raise SystemExit("docsearch: no folder at %s" % root)
        database.execute("insert or ignore into roots values (?)", (root,))
    roots = roots or [r for (r,) in database.execute("select path from roots")]
    if not roots:
        raise SystemExit("docsearch: give a folder to index, e.g. docsearch index ~/uploads ~/mac-files")
    model = None
    seen, added, failed = set(), 0, []
    began = time.time()
    for root in roots:
        for path, extension in walk(root):
            seen.add(path)
            try:
                status = os.stat(path)
            except OSError:
                continue
            if status.st_size > LARGEST:
                continue
            row = database.execute("select mtime, size from files where path = ?", (path,)).fetchone()
            if row and row[0] == status.st_mtime and row[1] == status.st_size:
                continue
            try:
                pieces = chunks(extract(path, extension))
            except Exception as error:
                failed.append("%s (%s)" % (path, error))
                continue
            database.execute("delete from chunks where path = ?", (path,))
            if pieces:
                model = model or embedder()
                vectors = list(model.embed([p[2] for p in pieces], batch_size=32))
                for (page, start, body), vector in zip(pieces, vectors):
                    vector = numpy.asarray(vector, dtype=numpy.float32)
                    vector /= (numpy.linalg.norm(vector) or 1.0)
                    database.execute("insert into chunks (path, page, start, body, vector) values (?, ?, ?, ?, ?)", (path, page, start, body, vector.tobytes()))
            database.execute("insert or replace into files values (?, ?, ?)", (path, status.st_mtime, status.st_size))
            database.commit()
            added += 1
    for (path,) in database.execute("select path from files").fetchall():
        if path not in seen and any(path.startswith(root + os.sep) for root in roots):
            database.execute("delete from files where path = ?", (path,))
            database.execute("delete from chunks where path = ?", (path,))
    database.commit()
    total = database.execute("select count(*) from files").fetchone()[0]
    print(json.dumps({"indexed": added, "files": total, "folders": roots, "seconds": round(time.time() - began), "failed": failed[:10]}, ensure_ascii=False))


def query(arguments):
    database = connect()
    rows = database.execute("select path, page, body, vector from chunks").fetchall()
    if not rows:
        raise SystemExit("docsearch: the index is empty; run docsearch index <folder> first")
    text = " ".join(arguments.words)
    model = embedder()
    embed = getattr(model, "query_embed", None) or model.embed
    needle = numpy.asarray(list(embed([text]))[0], dtype=numpy.float32)
    needle /= (numpy.linalg.norm(needle) or 1.0)
    matrix = numpy.frombuffer(b"".join(r[3] for r in rows), dtype=numpy.float32).reshape(len(rows), -1)
    scores = matrix @ needle
    words = [w for w in re.findall(r"\w+", text.lower()) if len(w) > 2]
    if words:
        scores = scores + numpy.array([0.08 * sum(w in r[2].lower() for w in words) / len(words) for r in rows], dtype=numpy.float32)
    results, files = [], {}
    for position in numpy.argsort(-scores):
        path, page, body, _ = rows[position]
        if files.get(path, 0) >= 2:
            continue
        files[path] = files.get(path, 0) + 1
        results.append({"path": path, "page": page if path.lower().endswith((".pdf", ".pptx")) else None, "score": round(float(scores[position]), 3), "text": body[:400]})
        if len(results) >= arguments.limit:
            break
    print(json.dumps(results, ensure_ascii=False, indent=1))


def status(arguments):
    database = connect()
    print(json.dumps({"folders": [r for (r,) in database.execute("select path from roots")], "files": database.execute("select count(*) from files").fetchone()[0], "chunks": database.execute("select count(*) from chunks").fetchone()[0], "model": open(MODEL_FILE).read().strip()}, ensure_ascii=False))


def forget(arguments):
    database = connect()
    for folder in arguments.folders:
        root = os.path.realpath(os.path.expanduser(folder))
        database.execute("delete from roots where path = ?", (root,))
        database.execute("delete from chunks where path like ?", (root + os.sep + "%",))
        database.execute("delete from files where path like ?", (root + os.sep + "%",))
    database.commit()
    status(arguments)


def main():
    parser = argparse.ArgumentParser(prog="docsearch", description="Search documents by meaning, offline.")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("index", help="add folders to the index or refresh it (only changed files are read)")
    command.add_argument("folders", nargs="*")
    command.set_defaults(run=index)
    command = commands.add_parser("query", help="find the passages that best match a question")
    command.add_argument("words", nargs="+")
    command.add_argument("-n", "--limit", type=int, default=8)
    command.set_defaults(run=query)
    command = commands.add_parser("status", help="indexed folders and counts")
    command.set_defaults(run=status)
    command = commands.add_parser("forget", help="remove folders from the index")
    command.add_argument("folders", nargs="+")
    command.set_defaults(run=forget)
    arguments = parser.parse_args()
    arguments.run(arguments)


if __name__ == "__main__":
    main()
