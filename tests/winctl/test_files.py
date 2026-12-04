import base64
import ntpath
import os
import sys

import pytest

from dictator.winctl.files import DRIVE_FIXED, DRIVE_REMOVABLE, MEMORY_SECONDS, FileGate, FileGateError, TextPreview

from .conftest import FakeConfirm

HOME = r"C:\Users\me"
TEMP = r"C:\Users\me\AppData\Local\Temp"
DICTATOR = r"C:\Users\me\AppData\Local\Dictator"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def gate(clock=None, data_drives=False, drive_types=None, dictator=DICTATOR):
    types = drive_types or {"C:\\": DRIVE_FIXED, "D:\\": DRIVE_FIXED, "E:\\": DRIVE_REMOVABLE}
    return FileGate(home=HOME, temp=TEMP, dictator_home=dictator, data_drives=lambda: data_drives,
                    now=clock or Clock(), drive_type=lambda root: types.get(root.upper(), 0),
                    resolve=lambda p: ntpath.normpath(p), system_drive="C:\\")


def reason(g, path):
    """The refusal for a path, or None when only existence would be checked next."""
    try:
        g.check(path)
    except FileGateError as e:
        return str(e)
    return None


@pytest.mark.parametrize("path,fragment", [
    (r"C:\Users\me\AppData\Roaming\Mozilla\Firefox\Profiles\x\logins.json", "AppData"),
    (r"C:\Users\me\AppData\Local\Google\Chrome\User Data\Default\Login Data", "AppData"),
    (r"C:\Users\me\.ssh\id_ed25519", ".ssh"),
    (r"c:\users\ME\.AWS\credentials", ".aws"),
    (r"C:\Users\me\.git-credentials", ".git-credentials"),
    (r"C:\Users\me\NTUSER.DAT", "registry hive"),
    (r"C:\Users\me\ntuser.dat.LOG1", "registry hive"),
    (r"C:\Windows\System32\config\SAM", "system folder"),
    (r"C:\ProgramData\x.txt", "system folder"),
    (r"C:\Program Files (x86)\app\a.dll", "isn't available"),
    (r"D:\$Recycle.Bin\x", "isn't available"),
    (r"C:\Users\me\AppData\Local\Dictator\secrets\model.bin", "Dictator's own data"),
])
def test_blocked(path, fragment):
    assert fragment in reason(gate(), path)


def test_dictator_home_blocked_even_outside_appdata():
    g = gate(dictator=r"C:\Users\me\DictatorData")
    assert "Dictator's own data" in reason(g, r"C:\Users\me\DictatorData\config.json")


@pytest.mark.parametrize("path,fragment", [
    (r"\\?\C:\Users\me\a.txt", "device and NT paths"),
    (r"\\.\PhysicalDrive0", "device and NT paths"),
    (r"\\server\share\a.txt", "network shares"),
    (r"Documents\a.txt", "full Windows path"),
    (r"C:\Users\me\a.txt:secret", "alternate data streams"),
    (r"C:\Users\me\CON", "device names"),
    (r"C:\Users\me\nul.txt", "device names"),
    (r"D:\data\a.txt", "only files in the user's folder"),
    (r"F:\x.txt", "only files in the user's folder"),
    ("", "path is required"),
])
def test_shape_and_roots(path, fragment):
    assert fragment in reason(gate(), path)


def test_allowed_roots_reach_the_existence_check():
    g = gate()
    for path in (r"C:\Users\me\Desktop\missing.png", TEMP + r"\x\missing.txt", r"E:\photos\missing.jpg",
                 r"~\Pictures\missing.png", r"%USERPROFILE%\missing.txt"):
        assert "no file at" in reason(g, path), path
    assert "no file at" in reason(gate(data_drives=True), r"D:\data\missing.txt")
    assert "only files" in reason(gate(data_drives=True), r"C:\elsewhere\missing.txt")   # system drive outside profile


def test_symlink_resolution_is_checked():
    g = gate()
    g.resolve = lambda p: r"C:\Users\me\.ssh\id_rsa" if p.endswith("innocent.txt") else p
    assert ".ssh" in reason(g, r"C:\Users\me\Desktop\innocent.txt")
    g.resolve = lambda p: r"\\?\UNC\server\share\x"
    assert "network shares" in reason(g, r"C:\Users\me\Desktop\link.txt")


def test_mentions_and_too_broad():
    clock = Clock()
    g = gate(clock)
    g.remember('{"saved": "C:\\\\Users\\\\me\\\\Renders\\\\cat.png", "dir": "C:\\\\Users\\\\me"}')
    g.remember(r"Exported to C:\Users\me\Exports\, then E:\ and C:\Users and D:\ were scanned.")
    assert g.was_mentioned(r"C:\Users\me\Renders\cat.png")
    assert g.was_mentioned(r"c:\users\ME\exports\deep\file.txt")      # a folder covers its subtree
    assert not g.was_mentioned(r"C:\Users\me\Desktop\other.png")      # the profile root is too broad
    assert not g.was_mentioned(r"E:\x.txt") and not g.was_mentioned(r"C:\Users\other\x")
    assert g.too_broad(r"C:\Users\someone") and g.too_broad("D:\\") and g.too_broad(TEMP)
    assert not g.too_broad(r"C:\Users\me\Desktop")
    clock.t += MEMORY_SECONDS + 1
    assert not g.was_mentioned(r"C:\Users\me\Renders\cat.png")


def test_paths_in_text_variants():
    g = gate()
    found = g.paths_in(r"see ~\Desktop\a.txt, %USERPROFILE%\b.md; and C:/Users/me/c.png.")
    assert found == [r"C:\Users\me\Desktop\a.txt", r"C:\Users\me\b.md", r"C:\Users\me\c.png"]


@pytest.fixture
def real_home(tmp_path):
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    (home / "AppData").mkdir()
    temp = home / "AppData" / "Local" / "Temp"
    temp.mkdir(parents=True)
    return home, temp


def real_gate(home, temp):
    return FileGate(home=str(home), temp=str(temp), dictator_home=str(home / "AppData" / "Local" / "Dictator"))


async def test_fetch_asks_unless_mentioned(real_home):
    home, temp = real_home
    f = home / "Desktop" / "report.txt"
    f.write_bytes(b"hello")
    g = real_gate(home, temp)
    confirm = FakeConfirm("declined")
    with pytest.raises(FileGateError, match="declined"):
        await g.fetch(str(f), confirm, chat="local-1")
    req = confirm.requests[0]
    assert req.kind == "macfile" and req.remote_ok and req.text == os.path.realpath(f)
    g.remember(f"wrote {f}")
    payload = await g.fetch(str(f), FakeConfirm("declined"))
    assert payload["name"] == "report.txt" and base64.b64decode(payload["data"]) == b"hello"
    assert payload["bytes"] == 5 and payload["mime_type"] == "text/plain"
    assert payload["mac_path"] == payload["windows_path"]


async def test_temp_inside_appdata_is_allowed_and_size_limit(real_home, monkeypatch):
    home, temp = real_home
    f = temp / "shot.png"
    f.write_bytes(b"\x89PNG")
    g = real_gate(home, temp)
    assert (await g.fetch(str(f), FakeConfirm()))["mime_type"] == "image/png"
    big = home / "Desktop" / "big.bin"
    big.write_bytes(b"0")
    monkeypatch.setattr("dictator.winctl.files.SIZE_LIMIT", 0)
    with pytest.raises(FileGateError, match="40 MB.*send_file tool its Windows path"):
        g.check(str(big))
    sent = g.check_send(str(big))                  # a Telegram send_file streams it: no size limit
    assert sent.size == 1 and str(sent.path) == os.path.realpath(big) and sent.mentioned is False
    g.remember(f"saved {big}")
    assert g.check_send(str(big)).mentioned is True
    with pytest.raises(ValueError, match="no file"):
        g.check_send(str(home / "Desktop"))
    with pytest.raises(ValueError, match="AppData"):
        g.check_send(str(home / "AppData" / "Roaming" / "x.txt"))
    with pytest.raises(FileGateError, match="no file"):
        g.check(str(home / "Desktop"))   # folders aren't files


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_junction_into_blocked_folder_is_refused(real_home):
    import subprocess
    home, temp = real_home
    secret = home / ".ssh"
    secret.mkdir()
    (secret / "id_rsa").write_text("k")
    link = home / "Desktop" / "innocent"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(secret)], check=True, capture_output=True)
    with pytest.raises(FileGateError, match=r"\.ssh"):
        real_gate(home, temp).check(str(link / "id_rsa"))


def test_text_preview(tmp_path):
    t = tmp_path / "a.md"
    t.write_bytes("# Salom\nдунё".encode())
    assert TextPreview().read(t)["text"] == "# Salom\nдунё"
    u = tmp_path / "u.txt"
    u.write_bytes("hi".encode("utf-16"))
    assert TextPreview().read(u)["text"] == "hi"
    b = tmp_path / "b.bin"
    b.write_bytes(b"\x00\x01\x02")
    info = TextPreview().read(b)
    assert "text" not in info and "get_mac_file" in info["note"]
