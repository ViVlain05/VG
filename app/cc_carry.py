"""Runs INSIDE the Windows VM as a part of cc_win.py (plain Python): what makes the work possible with Windows switched off
(Dima, 2026-12-25: «чтобы, не запуская виртуалку, я мог так же работать с этим всем»).

  folders   every folder a chat works in (C:\\Users\\<me>\\…) has a copy on the Mac, ~/VG-projects/<name>; changes go both ways.
            Two different edits of one file: the newer stays, the older is kept beside it. A deleted file goes to a trash.
  tails     <dir>/tail/<session>.jsonl: the live end of a conversation (after its last compaction, without pictures), enough
            for `claude --resume` on the server; <session>.json: {base: its last row, ts}
  back      <dir>/back/<session>.json from the Mac: what was said on the server while Windows was off. It is added to the end
            of the same conversation, only if nothing else was said here meanwhile; the answer is <session>.done: ok | split"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import unicodedata

HOME = os.path.expanduser("~")
SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".git", ".next", ".cache", "$recycle.bin"}
SKIP_FILES = {".ds_store", "thumbs.db", "desktop.ini"}
PART = ".vgpart"
FILE_MAX = 8 << 30
WHY: dict = {}               # what could not be copied and why (for the log)
FRESH = 3.0                  # a file changed this moment ago may still be being written
TAIL_QUIET, TAIL_LATEST = 12.0, 120.0
NO_CONTEXT = ("file-history-snapshot", "progress", "queue-operation", "last-prompt", "summary")


def slug(cwd):
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


# ------------------------------------------------------------------ which folders
def roots(cwds, mac_home):
    """[{win, mac, oneway}]: folders inside the user's own folder, two levels deep at least (never the whole Music), not the
    temporary ones; a folder inside another one goes with it."""
    home, picked = HOME.rstrip("\\/").lower() + os.sep, []
    for c in sorted({os.path.normpath(c) for c in cwds if c}, key=lambda c: (len(c), c.lower())):
        low = c.lower()
        rel = low[len(home):]
        if not low.startswith(home) or os.sep not in rel or rel.startswith("appdata") or rel.startswith("."):
            continue
        if any(low == p.lower() or low.startswith(p.lower() + os.sep) for p in picked) or not os.path.isdir(c):
            continue
        picked.append(c)
    base, out, used = os.path.join(mac_home, "VG-projects"), [], set()
    for c in picked:
        name = os.path.basename(c)
        if name.lower() in used:
            name = os.path.basename(os.path.dirname(c)) + " " + name
        used.add(name.lower())
        out.append({"win": c, "mac": os.path.join(base, name), "name": name})
        out.append({"win": os.path.join(HOME, ".claude", "projects", slug(c), "memory"), "extra": True,
                    "mac": os.path.join(base, ".claude", "memory", name), "name": name + ":memory"})
    if picked:
        out.append({"win": os.path.join(HOME, ".claude", "skills"), "mac": os.path.join(base, ".claude", "skills"),
                    "name": ":skills", "oneway": True, "extra": True})
    return out


# ------------------------------------------------------------------ two copies of a folder
def key(rel):
    return unicodedata.normalize("NFC", rel).replace("\\", "/").lower()


def scan(root):
    """{key: (path from the root, size, time)}; None when a part could not be read (then nothing counts as deleted)."""
    out, stack, whole = {}, [""], True
    while stack:
        d = stack.pop()
        try:
            with os.scandir(os.path.join(root, d) if d else root) as it:
                for e in it:
                    low = e.name.lower()
                    rel = os.path.join(d, e.name) if d else e.name
                    try:
                        if e.is_symlink() or getattr(e.stat(follow_symlinks=False), "st_reparse_tag", 0):
                            continue
                        if e.is_dir(follow_symlinks=False):
                            if low not in SKIP_DIRS and not low.startswith(".vg-"):
                                stack.append(rel)
                        elif low not in SKIP_FILES and not low.endswith(PART) and not low.startswith("._"):
                            st = e.stat(follow_symlinks=False)
                            if st.st_size <= FILE_MAX:
                                out[key(rel)] = (rel, st.st_size, round(st.st_mtime, 2))
                    except OSError:
                        whole = False
        except OSError:
            whole = False
    return out, whole


def _same(a, b):
    return bool(a and b) and a[0] == b[0] and abs(a[1] - b[1]) <= 2.0


def _digest(p):
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.digest()


def _copy(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + PART
    try:
        a = os.stat(src)
        shutil.copyfile(src, tmp)
        b = os.stat(src)
        if (a.st_size, a.st_mtime) != (b.st_size, b.st_mtime) or os.path.getsize(tmp) != b.st_size:
            raise OSError("changed while copying")
        os.utime(tmp, (b.st_atime, b.st_mtime))
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    st = os.stat(dst)
    return [st.st_size, round(st.st_mtime, 2)]


def _aside(p, who):
    stem, ext = os.path.splitext(p)
    q = f"{stem} ({who} {time.strftime('%d.%m %H-%M')}){ext}"
    n = 2
    while os.path.exists(q):
        q = f"{stem} ({who} {time.strftime('%d.%m %H-%M')} {n}){ext}"
        n += 1
    os.replace(p, q)


def _trash(p, root, rel, trash):
    q = os.path.join(trash, time.strftime("%Y-%m-%d"), os.path.basename(root), rel)
    if os.path.exists(q):
        q += time.strftime(" %H-%M-%S")
    os.makedirs(os.path.dirname(q), exist_ok=True)
    shutil.move(p, q)


def sync(win, mac, state, trash_win, trash_mac, oneway=False, save=lambda: None, note=lambda left: None):
    """One pass. state {key: [win size, win time, mac size, mac time]} = how both looked when they were last the same.
    Returns {copied, left (busy or failed: next time), conflicts, trashed}."""
    res = {"copied": 0, "left": 0, "conflicts": 0, "trashed": 0}
    if not os.path.isdir(win):
        if oneway or not os.path.isdir(mac) or state:       # gone in Windows as a whole: never taken for «delete everything»
            return res
        os.makedirs(win, exist_ok=True)
    if not os.path.isdir(mac):
        state.clear()                                       # the copy was removed as a whole: made anew, nothing is deleted
        os.makedirs(mac, exist_ok=True)
    w, whole_w = scan(win)
    m, whole_m = scan(mac)
    lost_w = sum(1 for k in state if k not in w and k in m)
    lost_m = sum(1 for k in state if k not in m and k in w)
    many = max(30, len(state) * 0.3)                        # half a folder gone at once is a mishap: brought back, not repeated
    del_ok_w, del_ok_m = whole_w and lost_w <= many, whole_m and lost_m <= many and not oneway
    now, todo = time.time(), []
    for k in set(w) | set(m) | set(state):
        a, b, s = w.get(k), m.get(k), state.get(k)
        if not a and not b:
            state.pop(k, None)
            continue
        ch_a = bool(a) and not (s and _same(a[1:], s[:2]))
        ch_b = bool(b) and not (s and _same(b[1:], s[2:]))
        if a and b and not ch_a and not ch_b:
            continue
        todo.append((k, a, b, s, ch_a, ch_b))
    for i, (k, a, b, s, ch_a, ch_b) in enumerate(todo):
        if i % 100 == 0:
            note(len(todo) - i)
            save()
        try:
            pa = os.path.join(win, a[0] if a else b[0])
            pb = os.path.join(mac, b[0] if b else a[0])
            if any(x and ch and now - x[2] < FRESH for x, ch in ((a, ch_a), (b, ch_b))):
                res["left"] += 1
                continue
            if a and b:
                if ch_a and ch_b or oneway:
                    if a[1] == b[1] and (_same(a[1:], b[1:]) or _digest(pa) == _digest(pb)):
                        state[k] = [a[1], a[2], b[1], b[2]]
                        continue
                    if not oneway:
                        res["conflicts"] += 1
                        if a[2] >= b[2]:
                            _aside(pb, "с Мака")
                        else:
                            _aside(pa, "из Windows")
                        ch_a = a[2] >= b[2]
                    else:
                        ch_a = True
                if ch_a:
                    state[k] = [a[1], a[2], *_copy(pa, pb)]
                else:
                    state[k] = [*_copy(pb, pa), b[1], b[2]]
                res["copied"] += 1
            elif a:
                if s and not ch_a and del_ok_m:             # deleted on the Mac, untouched here
                    _trash(pa, win, a[0], trash_win)
                    state.pop(k, None)
                    res["trashed"] += 1
                else:
                    state[k] = [a[1], a[2], *_copy(pa, pb)]
                    res["copied"] += 1
            elif s and not ch_b and del_ok_w:
                _trash(pb, mac, b[0], trash_mac)
                state.pop(k, None)
                res["trashed"] += 1
            elif not oneway:
                state[k] = [*_copy(pb, pa), b[1], b[2]]
                res["copied"] += 1
        except OSError as e:
            res["left"] += 1
            WHY[k] = str(e)[:160]
    save()
    return res


# ------------------------------------------------------------------ the end of a conversation
BOUND = b'"compact_boundary"'


def last_boundary(path, frm=0, known=0):
    """Where the last compaction row starts (known = the answer for the first `frm` bytes)."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        end, step = size, 32 << 20
        while end > frm:
            start = max(frm, end - step)
            f.seek(start)
            buf = f.read(min(size, end + 64) - start)
            at = len(buf)
            while True:
                at = buf.rfind(BOUND, 0, at)
                if at < 0:
                    break
                ls = _line_start(f, start + at)
                f.seek(ls)
                try:
                    o = json.loads(f.readline())
                    if o.get("type") == "system" and o.get("subtype") == "compact_boundary" and not o.get("isSidechain"):
                        return ls
                except ValueError:
                    pass
            end = start
    return known


def _line_start(f, pos):
    while pos > 0:
        a = max(0, pos - 65536)
        f.seek(a)
        i = f.read(pos - a).rfind(b"\n")
        if i >= 0:
            return a + i + 1
        pos = a
    return 0


def slim(o):
    """A row without what Claude doesn't need to go on: pictures, the program's own copy of a tool's result."""
    def walk(v):
        if isinstance(v, list):
            return [{"type": "text", "text": "[картинка: осталась в Windows]"} if isinstance(x, dict) and x.get("type") in ("image", "document")
                    and isinstance(x.get("source"), dict) else walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v
    if isinstance(o.get("message"), dict):
        o["message"] = walk(o["message"])
    if isinstance(o.get("attachment"), dict):
        o["attachment"] = walk(o["attachment"])
    if len(json.dumps(o.get("toolUseResult"), ensure_ascii=False)) > 2000:
        o["toolUseResult"] = "…"
    return o


def tail(path, start):
    """(rows as text, the last row's uuid, its time). The first row stands on its own."""
    out, base, ts = [], None, ""
    with open(path, "rb") as f:
        f.seek(start)
        for ln in f:
            if not ln.endswith(b"\n"):
                break
            try:
                o = json.loads(ln)
            except ValueError:
                continue
            if o.get("uuid"):
                base, ts = o["uuid"], o.get("timestamp") or ts
            if o.get("isSidechain") or o.get("type") in NO_CONTEXT:
                continue
            out.append(json.dumps(slim(o), ensure_ascii=False))
    return out, base, ts


def last_uuid(path):
    size = os.path.getsize(path)
    span = 1 << 20
    with open(path, "rb") as f:
        while True:
            f.seek(max(0, size - span))
            for ln in reversed(f.read().split(b"\n")[0 if span >= size else 1:]):
                if b'"uuid"' in ln:
                    try:
                        u = json.loads(ln).get("uuid")
                        if u:
                            return u
                    except ValueError:
                        pass
            if span >= size:
                return None
            span *= 8


def bring_back(d, path, projects):
    """What was said on the server goes to the end of the conversation. ok | split (something else was said here too)."""
    lines = [x for x in d.get("lines") or [] if isinstance(x, dict)]
    cwd = d.get("cwd") or ""
    for o in lines:
        if "cwd" in o and cwd:
            o["cwd"] = cwd
    if not lines:
        return "ok"
    data = "".join(json.dumps(o, ensure_ascii=False) + "\n" for o in lines).encode("utf-8")
    if not path:
        if d.get("base") or not cwd:
            return "split"
        path = os.path.join(projects, slug(cwd), d["sid"] + ".jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "xb") as f:
            f.write(data)
        return "ok"
    last = last_uuid(path)
    if last == lines[-1].get("uuid"):                       # already there (the answer got lost)
        return "ok"
    if last != d.get("base"):
        return "split"
    with open(path, "rb+") as f:
        f.seek(0, 2)
        size = f.tell()
        if size:
            f.seek(size - 1)
            if f.read(1) != b"\n":
                data = b"\n" + data
        f.seek(0, 2)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except OSError:
            f.truncate(size)
            raise
    return "ok"


# ------------------------------------------------------------------ at work
class Carry:
    def __init__(self, out, tools):
        """tools: read_json, write_json, find(sid) -> path, free(sid), projects, cache"""
        self.out, self.t = out, tools
        self.sids, self.cwds, self.seen, self.live = {}, [], {}, {}
        self.mac_home = os.path.dirname(os.path.dirname(os.path.abspath(out)))
        for f in (self._sessions, self._folders):
            threading.Thread(target=f, daemon=True).start()

    def feed(self, chats, live):
        """From the main loop: the app's chats now; VG adds its own in want.json."""
        w = self.t["read_json"](os.path.join(self.out, "want.json"), {}) or {}
        self.sids = {**{x: 1 for x in w.get("sids") or []}, **{c["sid"]: 1 for c in chats if not c["archived"]}}
        self.cwds = [c["cwd"] for c in chats if not c["archived"]] + list(w.get("cwds") or [])
        self.live = live

    def _log(self, *a):
        try:
            with open(os.path.join(self.out, "carry.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%m-%d %H:%M:%S ") + " ".join(map(str, a)) + "\n")
        except OSError:
            pass

    def _sessions(self):
        while True:
            try:
                self._backs()
                for sid in list(self.sids):
                    self._tail(sid)
            except Exception as e:  # noqa: BLE001
                self._log("sessions:", type(e).__name__, e)
            time.sleep(4)

    def _backs(self):
        d = os.path.join(self.out, "back")
        for n in os.listdir(d) if os.path.isdir(d) else []:
            if not n.endswith(".json"):
                continue
            p = os.path.join(d, n)
            j = self.t["read_json"](p)
            if not isinstance(j, dict) or not j.get("sid"):
                continue
            path = self.t["find"](j["sid"])
            if path and self.t["free"](j["sid"]) in ("busy", "tasks"):
                continue
            r = bring_back(j, path, self.t["projects"])
            self._log("back", j["sid"], len(j.get("lines") or []), r)
            self.t["write_json"](p[:-5] + ".done", {"r": r, "t": j.get("t")})
            os.unlink(p)
            self.seen.pop(j["sid"], None)

    def _tail(self, sid):
        path = self.t["find"](sid)
        if not path or os.path.exists(os.path.join(self.out, "back", sid + ".json")):
            return
        size, now = os.path.getsize(path), time.time()
        s = self.seen.setdefault(sid, {"size": -1, "at": now, "done": -1, "t": 0.0, "scan": 0, "cut": 0})
        if size != s["size"]:
            s["size"], s["at"] = size, now
        meta = os.path.join(self.out, "tail", sid + ".json")
        if s["done"] < 0:
            old = self.t["read_json"](meta, {}) or {}
            if old.get("size") == size:
                s.update(done=size, cut=old.get("cut") or 0, scan=size)
        if size == s["done"] or now - s["at"] < TAIL_QUIET and now - s["t"] < TAIL_LATEST:
            return
        if size < s["scan"]:
            s.update(scan=0, cut=0)
        s["cut"], s["scan"] = last_boundary(path, s["scan"], s["cut"]), size
        rows, base, ts = tail(path, s["cut"])
        os.makedirs(os.path.dirname(meta), exist_ok=True)
        tmp = meta[:-5] + ".jsonl" + PART
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(rows) + "\n")
        os.replace(tmp, meta[:-5] + ".jsonl")
        self.t["write_json"](meta, {"base": base, "ts": ts, "rows": len(rows), "size": size, "cut": s["cut"]})
        s.update(done=size, t=now)

    def _folders(self):
        rj, wj = self.t["read_json"], self.t["write_json"]
        info, took, last, tok, tries = {}, 0.0, 0.0, None, 0
        while True:
            time.sleep(3)
            req = rj(os.path.join(self.out, "sync_req.json"))
            if req == tok and time.time() - last < max(45.0, took * 8) or not self.cwds:
                continue
            t0 = time.time()
            left = 0
            WHY.clear()
            for r in roots(self.cwds, self.mac_home):
                try:
                    f = os.path.join(self.t["cache"], "folders", hashlib.sha1(r["win"].lower().encode()).hexdigest()[:12] + ".json")
                    st = rj(f, {}) or {}
                    me = info.setdefault(r["win"], {"name": r["name"], "win": r["win"], "mac": r["mac"], "extra": bool(r.get("extra")),
                                                    "ready": bool(rj(f + ".ready"))})

                    def note(left, me=me):
                        me["todo"] = left
                        wj(os.path.join(self.out, "carry.json"), {"req": tok, "folders": list(info.values())})
                    res = sync(r["win"], r["mac"], st, os.path.join(os.path.dirname(self.t["cache"]), "trash"),
                               os.path.join(self.mac_home, "VG-projects", ".vg-trash"), bool(r.get("oneway")),
                               save=lambda f=f, st=st: wj(f, st), note=note)
                    if any(res.values()):
                        self._log("folder", r["name"], res)
                    me.update(todo=0, left=res["left"], t=time.time(), ready=True)
                    wj(f + ".ready", True)
                    left += res["left"]
                except Exception as e:  # noqa: BLE001
                    self._log("folder", r["name"], type(e).__name__, e)
            md = os.path.join(HOME, ".claude", "CLAUDE.md")
            try:
                if os.path.isfile(md) and self.cwds:
                    q = os.path.join(self.mac_home, "VG-projects", ".claude", "CLAUDE.md")
                    if not os.path.exists(q) or _digest(q) != _digest(md):
                        _copy(md, q)
            except OSError as e:
                self._log("CLAUDE.md", e)
            if WHY:
                self._log("not copied:", list(WHY.items())[:5])
            if req != tok and left and tries < 10:       # VG waits for its files: the ones just written go a moment later
                tries += 1
                last = 0.0
                continue
            tries = 0
            tok, last, took = req, time.time(), time.time() - t0
            wj(os.path.join(self.out, "carry.json"), {"req": tok, "folders": list(info.values()), "took": round(took, 1)})
