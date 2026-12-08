"""The working folder (app/sync.py): two-way sync with a fake server (a plain folder), temp HOME, nothing real."""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="vgsync-"))
os.environ["HOME"] = str(TMP)
os.environ["USERPROFILE"] = str(TMP)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import sync  # noqa: E402

FAILED = []


def check(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        FAILED.append(name)


class FakeServer:
    """~/sync on the server as a local folder, same primitives as sync.Hub / sync.Pc."""
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def ls(self):
        return {p.relative_to(self.root).as_posix(): (p.stat().st_size, int(p.stat().st_mtime * 1000))
                for p in self.root.rglob("*") if p.is_file()}

    def get(self, rel, dst):
        shutil.copyfile(self.root / rel, dst)
        st = (self.root / rel).stat()
        os.utime(dst, (st.st_atime, st.st_mtime))

    def put(self, rel, src, m):
        d = self.root / rel
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, d)
        os.utime(d, (time.time(), m / 1000))

    def rm(self, rel):
        (self.root / rel).unlink(missing_ok=True)


# ---- plan()
L = {"a": (1, 1000)}
check("plan: new local -> up", sync.plan({"a": (1, 1000)}, {}, {}) == [("up", "a")])
check("plan: new remote -> down", sync.plan({}, {"a": (1, 1000)}, {}) == [("down", "a")])
check("plan: same -> nothing", sync.plan(L, {"a": (1, 1500)}, {}) == [])
check("plan: deleted remote -> rm_local", sync.plan(L, {}, {"a": [1, 1000]}) == [("rm_local", "a")])
check("plan: deleted local -> rm_remote", sync.plan({}, L, {"a": [1, 1000]}) == [("rm_remote", "a")])
check("plan: local changed -> up", sync.plan({"a": (2, 9000)}, L, {"a": [1, 1000]}) == [("up", "a")])
check("plan: remote changed -> down", sync.plan(L, {"a": (2, 9000)}, {"a": [1, 1000]}) == [("down", "a")])
check("plan: both changed, local newer", sync.plan({"a": (2, 9000)}, {"a": (3, 5000)}, {"a": [1, 1000]}) == [("conflict_up", "a")])
check("plan: edited locally after remote delete -> up again", sync.plan({"a": (2, 9000)}, {}, {"a": [1, 1000]}) == [("up", "a")])
check("plan: skips junk", sync.plan({".DS_Store": (1, 1), "x.part": (1, 1)}, {}, {}) == [])

# ---- full passes
srv = FakeServer(TMP / "server")
sync.Hub = lambda: srv                                   # the transport for a "paired" device
sync.mode = lambda: "hub"
local = TMP / "VG Sync"
sync.set_opts(on=True, d=str(local))
time.sleep(0.2)

(local / "проект").mkdir(parents=True, exist_ok=True)
(local / "проект" / "сценарий.txt").write_text("привет", encoding="utf-8")
(local / ".DS_Store").write_text("x")
sync.run_once("t1")
check("up: file reached the server", (srv.root / "проект" / "сценарий.txt").read_text(encoding="utf-8") == "привет")
check("up: junk stays local", not (srv.root / ".DS_Store").exists())

(srv.root / "out").mkdir()
(srv.root / "out" / "render.mp4").write_bytes(b"\x00\x01" * 5000)
sync.run_once("t2")
check("down: Claude's file came here", (local / "out" / "render.mp4").read_bytes() == b"\x00\x01" * 5000)

st = sync.cfg()["state"]
check("state has both files", set(st) == {"проект/сценарий.txt", "out/render.mp4"})

(srv.root / "out" / "render.mp4").unlink()
sync.run_once("t3")
check("remote delete -> local to .vg-trash", not (local / "out" / "render.mp4").exists()
      and any(p.name == "render.mp4" for p in (local / sync.TRASH).rglob("*")))

(local / "проект" / "сценарий.txt").unlink()
sync.run_once("t4")
check("local delete -> gone on the server", not (srv.root / "проект" / "сценарий.txt").exists())

(local / "doc.txt").write_text("v1", encoding="utf-8")
sync.run_once("t5")
time.sleep(0.05)
(local / "doc.txt").write_text("локальная правка", encoding="utf-8")
os.utime(local / "doc.txt", (time.time(), time.time() - 100))
(srv.root / "doc.txt").write_text("правка на сервере", encoding="utf-8")
sync.run_once("t6")
check("conflict: newer (server) wins the name", (local / "doc.txt").read_text(encoding="utf-8") == "правка на сервере")
check("conflict: ours kept as a copy", (local / "doc (конфликт).txt").read_text(encoding="utf-8") == "локальная правка")
sync.run_once("t7")
check("conflict copy goes up too", (srv.root / "doc (конфликт).txt").exists())
check("prompt note mentions the folder", str(local) in sync.prompt_note() and "~/sync" in sync.prompt_note())
check("no error", not sync.public()["error"])

shutil.rmtree(TMP, ignore_errors=True)
print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
