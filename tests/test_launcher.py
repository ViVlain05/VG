"""launcher/boot.py (portable VG: Mac .app and Windows VG.exe): the bundled code is copied to the data folder, an update
that brought a newer version there is NOT overwritten by the older bundled code, a newer bundle refreshes the code but
keeps the engines' venvs, and `--vg-wait-pid` (the restart after an update) waits for the old process and is stripped.
Runs boot.py for real in a subprocess with a fake bundle and a temp HOME / APPDATA.
Run:  python tests/test_launcher.py"""
import json, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
SHELL = TMP / "shell"                              # what the .app / exe carries: boot.py + code/
BUNDLED = SHELL / "code"
ENV = {**os.environ, "HOME": str(TMP / "home"), "APPDATA": str(TMP / "appdata")}
ENV.pop("VG_APP_VERSION", None)
SUP = (TMP / "home" / "Library" / "Application Support" / "VG") if sys.platform == "darwin" else TMP / "appdata" / "VG"
CODE = SUP / "code"
MAIN = """import json, os, sys
from pathlib import Path
here = Path(__file__).resolve().parent.parent
(here.parent / "out.json").write_text(json.dumps({"version": (here / "VERSION").read_text().strip(), "argv": sys.argv[1:],
    "app": os.environ.get("VG_APP_VERSION"), "cwd": os.getcwd(), "marker": (here / "app" / "marker").exists()}))
"""


def bundle(ver, build):
    shutil.rmtree(BUNDLED, ignore_errors=True)
    (BUNDLED / "app").mkdir(parents=True)
    (BUNDLED / "app" / "main.py").write_text(MAIN)
    (BUNDLED / "VERSION").write_text(ver + "\n")
    (BUNDLED / "BUILD").write_text(build)


def boot(*args) -> dict:
    (SUP / "out.json").unlink(missing_ok=True)
    r = subprocess.run([sys.executable, str(SHELL / "boot.py"), *args], env=ENV, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads((SUP / "out.json").read_text())


def test_launcher():
    SHELL.mkdir(parents=True)
    shutil.copy2(ROOT / "launcher" / "boot.py", SHELL / "boot.py")
    bundle("1.0.0", "b1")
    o = boot("--flag")
    assert o["version"] == "1.0.0" and o["argv"] == ["--flag"] and o["app"] == "1.0.0"
    assert Path(o["cwd"]).resolve() == CODE.resolve()
    (CODE / "VERSION").write_text("1.1.0")         # what an installed update leaves (VERSION, not BUILD)
    (CODE / "app" / "marker").write_text("from the update")
    (CODE / ".venv-img").mkdir()
    o = boot()
    assert o["version"] == "1.1.0" and o["marker"] and o["app"] == "1.0.0", o    # the update survives a restart
    bundle("1.0.0", "b2")                            # the same old VG.exe rebuilt: still older than the update
    assert boot()["version"] == "1.1.0"
    bundle("1.2.0", "b3")                            # a newer VG.exe/.app installed: its code wins, venvs stay
    o = boot()
    assert o["version"] == "1.2.0" and not o["marker"] and o["app"] == "1.2.0" and (CODE / ".venv-img").is_dir()
    print("refresh ok")
    old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"])
    threading.Thread(target=old.wait, daemon=True).start()     # reap it at once (no zombie for kill -0 on the Mac)
    t0 = time.time()
    o = boot("--vg-wait-pid", str(old.pid), "--x")
    waited = time.time() - t0
    assert o["argv"] == ["--x"] and 1.5 <= waited < 15, (o, waited)
    t0 = time.time()
    assert boot("--vg-wait-pid", str(old.pid))["argv"] == [] and time.time() - t0 < 10   # already gone: no wait
    assert boot("--vg-wait-pid")["argv"] == []
    print("wait-pid ok (%.1fs)" % waited)


if __name__ == "__main__":
    test_launcher()
    print("all ok")
