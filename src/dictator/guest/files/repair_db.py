#!/usr/bin/env python3
import glob
import os
import shutil
import sqlite3
import subprocess
import sys
import time

root = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.hermes")


def healthy(path):
    try:
        connection = sqlite3.connect("file:" + path + "?mode=ro", uri=True, timeout=10)
        try:
            return connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            connection.close()
    except sqlite3.Error:
        return False


def recover(broken, path):
    if shutil.which("sqlite3"):
        dump = subprocess.run(["sqlite3", broken, ".recover"], capture_output=True, timeout=600)
        if dump.returncode == 0 and dump.stdout:
            subprocess.run(["sqlite3", path], input=dump.stdout, capture_output=True, timeout=600)
            if healthy(path):
                return "recovered with sqlite3 .recover"
            os.remove(path)
    try:
        source = sqlite3.connect(broken, timeout=10)
        target = sqlite3.connect(path)
        try:
            for statement in source.iterdump():
                try:
                    target.execute(statement)
                except sqlite3.Error:
                    pass
        except sqlite3.Error:
            pass
        target.commit()
        source.close()
        target.close()
        if healthy(path):
            return "recovered what was readable"
    except sqlite3.Error:
        pass
    if os.path.exists(path):
        os.remove(path)
    return "started empty"


for path in sorted(glob.glob(os.path.join(root, "*.db"))):
    if healthy(path):
        continue
    broken = path + ".malformed-" + time.strftime("%Y%m%d-%H%M%S")
    os.replace(path, broken)
    for suffix in ("-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.replace(path + suffix, broken + suffix)
    print("repair: %s was damaged, %s; the damaged copy is %s" % (os.path.basename(path), recover(broken, path), os.path.basename(broken)))
