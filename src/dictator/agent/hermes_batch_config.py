"""Apply many `hermes config set/unset` commands in ONE Hermes Python process (native mode).

Run with Hermes' own venv Python and HERMES_HOME set. Reads JSON from stdin:
  {"set": [[key, value], ...], "unset": [key, ...]}
Prints one JSON line {"ok": n, "failed": [[key, message], ...]}. Each spawn of hermes.exe costs ~1.6 s on
Windows, so the ~70 settings Dictator applies would take two minutes one by one.
"""
import contextlib
import io
import json
import sys


def main() -> int:
    from hermes_cli.config import set_config_value, unset_config_value

    job = json.loads(sys.stdin.read() or "{}")
    ok, failed = 0, []
    for key in job.get("unset", []):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                unset_config_value(key)
            ok += 1
        except SystemExit:
            ok += 1  # unsetting a missing key exits non-zero; that's fine
        except Exception as e:  # noqa: BLE001
            failed.append([key, str(e)])
    for key, value in job.get("set", []):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                set_config_value(key, str(value), force=True)
            ok += 1
        except SystemExit as e:
            if e.code not in (0, None):
                failed.append([key, out.getvalue().strip()[-300:]])
            else:
                ok += 1
        except Exception as e:  # noqa: BLE001
            failed.append([key, f"{e.__class__.__name__}: {e}"])
    print(json.dumps({"ok": ok, "failed": failed}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
