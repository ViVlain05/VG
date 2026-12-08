"""The working folder (Dima, 2026-12-08): a folder on this computer mirrors ~/sync on the server, both ways.

  guest  (paired by a code)   -> the hub: GET /hub/sync, GET|PUT|DELETE /hub/sync/file   (~/sync of the device)
  owner  (the PC over ssh)    -> ssh pc wsl -u root vghub sync-* owner                    (/home/vg/sync)

Claude on the server works in ~/sync; what the user drops into the folder here is there before the next turn, what Claude
makes there shows up here right after it. Runs before and after every server turn and every SYNC_EVERY s in the
background. Two-way by the last synced state (state.json): a side changed since then wins; both changed -> the newer
wins, the other is kept as «имя (конфликт).ext». Deletions follow too; a file deleted here goes to .vg-trash, never gone."""
from __future__ import annotations

import base64
import gzip
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import HOME, IS_WIN, log, read_json, write_json

bp = Blueprint("sync", __name__)
CFG = HOME / ".config" / "vg" / "sync.json"
DEFAULT_DIR = HOME / "VG Sync"
SYNC_EVERY = 30.0
TRASH = ".vg-trash"
SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini", ".localized", TRASH}
FILE_MAX = 4 << 30
SAME_MS = 2000                       # mtimes within 2 s are the same (FAT/exFAT, rounding)
SSH = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "pc",
       "wsl", "-d", "vgclaude", "-u", "root", "--", "/usr/local/bin/vghub"]
NOWIN = 0x08000000 if IS_WIN else 0
_lock = threading.Lock()
_status: dict = {"busy": False, "last": 0.0, "error": "", "files": 0, "up": 0, "down": 0}
_started = False


class SyncError(RuntimeError):
    pass


# ------------------------------------------------------------------ settings
def cfg() -> dict:
    return read_json(CFG, {}) or {}


def _save(c: dict) -> None:
    CFG.parent.mkdir(parents=True, exist_ok=True)
    write_json(CFG, c)


def mode() -> str | None:
    """'hub' (paired device), 'pc' (the owner with the PC), None (nothing to sync with)."""
    from . import hub
    if hub.connected():
        return "hub"
    try:
        from . import pc_remote
        if pc_remote.configured():
            return "pc"
    except Exception:  # noqa: BLE001
        pass
    return None


def folder() -> Path:
    return Path(cfg().get("dir") or DEFAULT_DIR).expanduser()


def enabled() -> bool:
    return bool(cfg().get("on")) and mode() is not None


def remote_label() -> str:
    return "~/sync"


def set_opts(on: bool | None = None, d: str | None = None) -> dict:
    c = cfg()
    if d:
        p = Path(d).expanduser()
        if str(p) != c.get("dir"):
            c["dir"], c["state"] = str(p), {}           # another folder: start from scratch (nothing gets deleted)
    if on is not None:
        c["on"] = bool(on)
    _save(c)
    if c.get("on"):
        folder().mkdir(parents=True, exist_ok=True)
        start()
        kick()
    return public()


def prompt_note() -> str:
    """For Claude on the server (cc.compose): where the user's working folder is."""
    if not enabled():
        return ""
    return (f"[Рабочая папка пользователя: на сервере {remote_label()} ↔ у него на компьютере «{folder()}». "
            "Она синхронизируется сама: его файлы оттуда уже лежат в ~/sync, а то, что ты положишь в ~/sync, появится у "
            "него сразу после твоего ответа. Готовые результаты для пользователя клади туда.]")


# ------------------------------------------------------------------ transports
def _b64(p: str) -> str:
    return base64.urlsafe_b64encode(p.encode("utf-8")).decode().rstrip("=")


class Hub:
    def ls(self) -> dict:
        from . import hub
        j = hub._json(hub._g("/hub/sync", timeout=120))
        return {f["p"]: (int(f["s"]), int(f["m"])) for f in j.get("files") or []}

    def get(self, rel: str, dst: Path) -> None:
        from . import hub
        with hub._g(f"/hub/sync/file?p={_b64(rel)}", timeout=3600) as r, open(dst, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)

    def put(self, rel: str, src: Path, m: int) -> None:
        from . import hub
        size = src.stat().st_size
        h = {"x-size": str(size), "Content-Type": "application/octet-stream"}
        if src.suffix.lower() not in hub.PACKED and 4096 < size < (64 << 20):
            raw = src.read_bytes()
            z = gzip.compress(raw, 6)
            body = z if len(z) < len(raw) * 0.95 else raw
            if body is z:
                h["Content-Encoding"] = "gzip"
            h["Content-Length"] = str(len(body))
            hub._json(hub._g(f"/hub/sync/file?p={_b64(rel)}&m={m}", "PUT", body, h, 3600))
        else:
            h["Content-Length"] = str(size)
            with open(src, "rb") as f:
                hub._json(hub._g(f"/hub/sync/file?p={_b64(rel)}&m={m}", "PUT", f, h, 3600))

    def rm(self, rel: str) -> None:
        from . import hub
        hub._json(hub._g(f"/hub/sync/file?p={_b64(rel)}", "DELETE", timeout=60))


class Pc:
    def _run(self, args: list[str], stdin=None, stdout=subprocess.PIPE, timeout: float = 120) -> bytes:
        r = subprocess.run(SSH + args, stdin=stdin if stdin is not None else subprocess.DEVNULL, stdout=stdout,
                           stderr=subprocess.PIPE, timeout=timeout, creationflags=NOWIN)
        if r.returncode != 0:
            raise SyncError((r.stderr or b"").decode("utf-8", "replace").strip()[-200:] or f"ssh код {r.returncode}")
        return r.stdout or b""

    def ls(self) -> dict:
        import json
        j = json.loads(self._run(["sync-ls", "owner"]).decode("utf-8").strip().splitlines()[-1])
        return {f["p"]: (int(f["s"]), int(f["m"])) for f in j.get("files") or []}

    def get(self, rel: str, dst: Path) -> None:
        with open(dst, "wb") as f:
            self._run(["sync-get", "owner", _b64(rel)], stdout=f, timeout=3600)

    def put(self, rel: str, src: Path, m: int) -> None:
        with open(src, "rb") as f:
            self._run(["sync-put", "owner", _b64(rel), str(m)], stdin=f, timeout=3600)

    def rm(self, rel: str) -> None:
        self._run(["sync-rm", "owner", _b64(rel)])


def transport():
    m = mode()
    return Hub() if m == "hub" else Pc() if m == "pc" else None


# ------------------------------------------------------------------ the sync
def _skip(rel: str) -> bool:
    parts = rel.split("/")
    n = parts[-1]
    return any(p in SKIP_NAMES for p in parts) or n.startswith("~$") or n.endswith((".vgpart", ".part", ".crdownload",
                                                                                     ".download", ".tmp"))


def scan(root: Path) -> dict:
    res = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_NAMES and not d.startswith(".")]
        for n in fns:
            p = Path(dp) / n
            rel = p.relative_to(root).as_posix()
            if _skip(rel) or n.startswith("."):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size <= FILE_MAX:
                res[rel] = (st.st_size, int(st.st_mtime * 1000))
    return res


def _same(a, b) -> bool:
    return a is not None and b is not None and a[0] == b[0] and abs(a[1] - b[1]) < SAME_MS


def _conflict_name(rel: str) -> str:
    p = Path(rel)
    return str(p.with_name(f"{p.stem} (конфликт){p.suffix}").as_posix())


def _trash(root: Path, rel: str) -> None:
    src = root / rel
    if not src.exists():
        return
    dst = root / TRASH / time.strftime("%Y-%m-%d") / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst = dst.with_name(f"{dst.stem} {int(time.time())}{dst.suffix}")
    shutil.move(str(src), str(dst))
    for d in list(Path(rel).parents)[:-1]:
        try:
            (root / d).rmdir()
        except OSError:
            break


def plan(local: dict, remote: dict, last: dict) -> list[tuple[str, str]]:
    """[(action, rel)]: up, down, rm_local, rm_remote, conflict_up (local newer: keep the server's as a copy),
    conflict_down (server newer: keep ours as a copy). last: rel -> [size, mtime] as synced."""
    acts = []
    for rel in sorted(set(local) | set(remote)):
        if _skip(rel):
            continue
        lo, re_, la = local.get(rel), remote.get(rel), last.get(rel)
        la = tuple(la) if la else None
        if lo and re_:
            if _same(lo, re_):
                continue
            lch, rch = not _same(lo, la), not _same(re_, la)
            if lch and not rch:
                acts.append(("up", rel))
            elif rch and not lch:
                acts.append(("down", rel))
            else:
                acts.append(("conflict_up" if lo[1] >= re_[1] else "conflict_down", rel))
        elif lo:
            acts.append(("rm_local" if la and _same(lo, la) else "up", rel))   # was synced and gone there -> delete here
        else:
            acts.append(("rm_remote" if la and _same(re_, la) else "down", rel))
    return acts


def _down(t, root: Path, rel: str, dst_rel: str | None = None) -> None:
    dst = root / (dst_rel or rel)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".vgpart")
    try:
        t.get(rel, tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def run_once(reason: str = "") -> dict:
    """One full two-way pass. Never two at once: a caller waits for a running pass, then makes its own (files may have
    appeared after that one had already looked)."""
    if not enabled():
        return public()
    _lock.acquire()
    try:
        _status.update(busy=True, error="")
        c = cfg()
        root = folder()
        root.mkdir(parents=True, exist_ok=True)
        t = transport()
        remote = t.ls()
        local = scan(root)
        last = c.get("state") or {}
        up = down = 0
        for act, rel in plan(local, remote, last):
            try:
                if act == "up":
                    t.put(rel, root / rel, local[rel][1]); up += 1
                elif act == "down":
                    _down(t, root, rel); down += 1
                elif act == "rm_local":
                    _trash(root, rel)
                elif act == "rm_remote":
                    t.rm(rel)
                elif act == "conflict_up":       # ours is newer: the server's version lands next to it as a copy
                    _down(t, root, rel, _conflict_name(rel)); t.put(rel, root / rel, local[rel][1]); up += 1; down += 1
                elif act == "conflict_down":     # the server's is newer: ours stays as a copy, theirs takes the name
                    shutil.copy2(root / rel, root / _conflict_name(rel)); _down(t, root, rel); down += 1
            except Exception as e:  # noqa: BLE001  one file failing must not stop the rest
                log("[sync]", act, rel, "failed:", e)
                _status["error"] = f"{rel}: {e}"
        # the new synced state: what both sides hold now
        local2, remote2 = scan(root), t.ls()
        state = {}
        for rel, lo in local2.items():
            re_ = remote2.get(rel)
            if re_ and lo[0] == re_[0]:
                state[rel] = [lo[0], lo[1]]
                if abs(lo[1] - re_[1]) >= SAME_MS:   # keep both clocks comparable: align the local mtime to the server's
                    try:
                        os.utime(root / rel, (time.time(), re_[1] / 1000))
                        state[rel] = [lo[0], re_[1]]
                    except OSError:
                        pass
        c = cfg()
        c["state"] = state
        _save(c)
        _status.update(last=time.time(), files=len(state), up=_status["up"] + up, down=_status["down"] + down)
        if up or down:
            log(f"[sync] {reason or 'pass'}: ↑{up} ↓{down}, {len(state)} files")
    except Exception as e:  # noqa: BLE001
        _status["error"] = str(e)
        log("[sync] failed:", e)
    finally:
        _status["busy"] = False
        _lock.release()
    return public()


_wake = threading.Event()


def kick() -> None:
    _wake.set()


def _loop() -> None:
    while True:
        _wake.wait(SYNC_EVERY)
        _wake.clear()
        if enabled():
            run_once("background")


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="vg-sync").start()


def public() -> dict:
    m = mode()
    return {"ok": True, "available": m is not None, "mode": m, "on": bool(cfg().get("on")), "dir": str(folder()),
            "remote": remote_label(), **{k: _status[k] for k in ("busy", "last", "error", "files")}}


# ------------------------------------------------------------------ routes
@bp.get("/api/sync")
def api_state():
    return jsonify(public())


@bp.post("/api/sync")
def api_set():
    b = request.get_json(silent=True) or {}
    return jsonify(set_opts(b.get("on") if "on" in b else None, b.get("dir")))


@bp.post("/api/sync/now")
def api_now():
    return jsonify(run_once("by hand"))


@bp.post("/api/sync/open")
def api_open():
    from .common import open_path
    folder().mkdir(parents=True, exist_ok=True)
    open_path(str(folder()))
    return jsonify(ok=True)
