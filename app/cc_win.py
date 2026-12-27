"""Runs INSIDE the Windows VM (plain Python, no packages), started by app/cc_mirror.py through prlctl.

The Claude app and the Claude Code that VG starts keep their conversations in the same place there:
~/.claude/projects/<folder>/<session>.jsonl. So one chat can be continued from both sides; this file is VG's eyes there.

  loop <dir>    follow the app's chats and write them to <dir> (a folder on the Mac) while VG is alive:
                index.json  [{app_id, sid, title, cwd, archived, model, effort, updated, status, act, rev}]
                <app_id>.json  {rev, msgs: [{key, role, text, ts, files}]}
  free <sid>    before / after VG's own turn: the app keeps an idle process per chat that remembers the conversation as
                it was and never re-reads the file, so its next message would drop VG's turns. An idle one is ended (the
                app starts it again from the file); a working one is left alone. Prints VG_FREE none|freed|busy|tasks
  open <sid>    show a chat made in VG in the app too (the app's own link, claude://resume). Prints VG_OPEN ok
cc_carry.py beside it keeps what is needed to work with Windows switched off (folders on the Mac, the ends of conversations);
a conversation is written to in one case only: what was said on the server meanwhile is added to its end."""
import base64
import ctypes
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime

HOME = os.path.expanduser("~")
PROJECTS = os.path.join(HOME, ".claude", "projects")
LIVE = os.path.join(HOME, ".claude", "sessions")
CACHE = os.path.join(os.environ.get("LOCALAPPDATA") or HOME, "VG", "ccmirror")
CACHE_V = 3
EVERY = 2.0
BEAT_DEAD = 60.0          # VG writes <dir>/beat every few seconds; unchanged for this long = VG is gone
IMG_TURNS = 40            # pictures are taken out of the conversation only for its latest messages
IMG_MAX = 12 << 20
UUID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
REMINDER = re.compile(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>\s*", re.S)
PASTED = re.compile(r"</?pasted_content[^>]*>\n?")
MENTION = re.compile(r'@"(\\\\(?:Mac|psf)\\Home\\[^"]+)"\s*', re.I)
VG_FILES = re.compile(r"(?:^|\n\n)Файлы:\n((?:\\\\(?:Mac|psf)\\[^\n]+\n?)+)\s*$", re.I)
NOT_TYPED = ("<command-", "<local-command", "<task-notification", "<bash-", "<agent-message", "<cross-session",
             "Another Claude session", "[SYSTEM NOTIFICATION", "[Image:", "[Request interrupted", "Caveat:")


def read_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(p, v):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(v, f, ensure_ascii=False)
    for i in range(5):                 # the Mac may be reading it this very moment
        try:
            os.replace(tmp, p)
            return
        except OSError:
            time.sleep(0.1 * (i + 1))


def stamp(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


# ------------------------------------------------------------------ one conversation file
def typed(text):
    """What the person typed, or '' when the row was put there by the program."""
    t = PASTED.sub("", REMINDER.sub("", text or "")).strip()
    return "" if t.startswith(NOT_TYPED) else t


def split_files(text):
    """Files named by the app (@"\\\\Mac\\Home\\…") or by VG («Файлы:») -> (text, their paths on the Mac side)."""
    files = [m.group(1) for m in MENTION.finditer(text)]
    text = MENTION.sub("", text)
    m = VG_FILES.search(text)
    if m:
        files += [x.strip() for x in m.group(1).splitlines() if x.strip()]
        text = text[:m.start()]
    return text.strip(), files


def row_of(o, off):
    """(uuid, parent, kind, payload, ts, offset): kind u = typed by the person, a = Claude's text, t = a tool call,
    b = a turn started by the program, x = only a link in the chain."""
    uid = o.get("uuid")
    if not uid or o.get("isSidechain"):
        return None
    par, ts, ty = o.get("parentUuid") or o.get("logicalParentUuid"), stamp(o.get("timestamp")), o.get("type")
    kind, pay = "x", ""
    if ty == "assistant":
        blocks = (o.get("message") or {}).get("content") or []
        blocks = blocks if isinstance(blocks, list) else [{"type": "text", "text": str(blocks)}]
        txt = "\n\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        tool = next((b for b in blocks if b.get("type") == "tool_use"), None)
        if o.get("isApiErrorMessage"):        # «sign in again», «limit»: a state, not something Claude said
            pass
        elif txt:
            kind, pay = "a", txt
        elif tool:
            kind, pay = "t", str(tool.get("name") or "")
    elif ty == "user" and not o.get("isCompactSummary"):
        c = (o.get("message") or {}).get("content")
        blocks = c if isinstance(c, list) else [{"type": "text", "text": str(c or "")}]
        if not any(b.get("type") == "tool_result" for b in blocks):
            org = (o.get("origin") or {}).get("kind") if isinstance(o.get("origin"), dict) else None
            txt = typed("\n".join(b.get("text", "") for b in blocks if b.get("type") == "text"))
            pics = sum(b.get("type") == "image" for b in blocks)
            if o.get("isMeta"):
                kind = "b" if org and org != "human" else "x"
            elif org not in (None, "human") or not (txt or pics):
                kind = "b"
            else:
                kind, pay = "u", {"t": txt, "p": pics}
    elif ty == "attachment":
        a = o.get("attachment") or {}
        if a.get("type") == "queued_command" and (a.get("origin") or {}).get("kind", "human") == "human":
            p = a.get("prompt")
            if isinstance(p, list):
                p = "\n".join(b.get("text", "") for b in p if isinstance(b, dict) and b.get("type") == "text")
            txt = typed(str(p or ""))
            if txt and a.get("commandMode", "prompt") == "prompt":
                kind, pay = "u", {"t": txt, "p": 0}
    return [uid, par, kind, pay, ts, off]


class Talk:
    """One .jsonl, read once and then only its new lines; what was read is kept in %LOCALAPPDATA%\\VG\\ccmirror."""

    def __init__(self, sid):
        self.sid, self.path, self.off, self.rows, self.dirty = sid, None, 0, [], False
        d = read_json(self._cache(), {}) or {}
        if d.get("v") == CACHE_V:
            self.path, self.off, self.rows = d["path"], d["off"], d["rows"]

    def _cache(self):
        return os.path.join(CACHE, self.sid + ".json")

    def find(self):
        if not (self.path and os.path.exists(self.path)):
            hit = glob.glob(os.path.join(glob.escape(PROJECTS), "*", self.sid + ".jsonl"))
            p = max(hit, key=os.path.getmtime) if hit else None
            if p != self.path:
                self.path, self.off, self.rows = p, 0, []
        return self.path

    def update(self):
        """True when something new was read."""
        if not self.find():
            return False
        size = os.path.getsize(self.path)
        if size == self.off:
            return False
        if size < self.off:            # the file was replaced
            self.off, self.rows = 0, []
        with open(self.path, "rb") as f:
            f.seek(self.off)
            while True:
                ln = f.readline()
                if not ln.endswith(b"\n"):      # the end, or a line still being written
                    break
                if b'"uuid"' in ln:
                    try:
                        r = row_of(json.loads(ln), self.off)
                        if r:
                            self.rows.append(r)
                    except (ValueError, AttributeError, TypeError):
                        pass
                self.off += len(ln)
        self.dirty = True
        return True

    def keep(self):
        if self.dirty:
            write_json(self._cache(), {"v": CACHE_V, "path": self.path, "off": self.off, "rows": self.rows})
            self.dirty = False

    def chain(self):
        """The rows of the conversation as it stands: from its last row back to the start (abandoned branches left out)."""
        by = {r[0]: r for r in self.rows}
        out, seen = [], set()
        cur = self.rows[-1] if self.rows else None
        while cur and cur[0] not in seen:
            seen.add(cur[0])
            out.append(cur)
            cur = by.get(cur[1])
        return out[::-1]

    def messages(self):
        out, act, cut = [], "", True
        for uid, _par, kind, pay, ts, off in self.chain():
            if kind == "u":
                text, files = split_files(pay["t"])
                if out and out[-1]["role"] == "user" and text and out[-1]["text"] == text and not pay["p"]:
                    continue                          # sent again after «sign in»: once is enough
                out.append({"key": uid, "role": "user", "text": text, "files": files, "ts": ts, "pics": pay["p"], "off": off})
                act, cut = "", True
            elif kind == "b":
                act, cut = "", True
            elif kind == "t":
                act = pay
            elif kind == "a":
                act = ""
                if out and out[-1]["role"] == "assistant" and not cut:
                    out[-1]["text"] += "\n\n" + pay
                    out[-1]["ts"] = ts
                else:
                    out.append({"key": uid, "role": "assistant", "text": pay, "ts": ts})
                    cut = False
        return out, act

    def pictures(self, off, uid, folder):
        """The images of one user message as files in <folder>/img; returns their names."""
        names = []
        try:
            with open(self.path, "rb") as f:
                f.seek(off)
                o = json.loads(f.readline())
            for i, b in enumerate(o["message"]["content"]):
                src = b.get("source") or {}
                if b.get("type") != "image" or src.get("type") != "base64" or len(src.get("data", "")) > IMG_MAX:
                    continue
                ext = {"image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}.get(src.get("media_type"), "png")
                name = f"{uid[:8]}{uid[-4:]}-{i}.{ext}"
                p = os.path.join(folder, "img", name)
                if not os.path.exists(p):
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    with open(p + ".tmp", "wb") as f:
                        f.write(base64.b64decode(src["data"]))
                    os.replace(p + ".tmp", p)
                names.append(name)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return names


# ------------------------------------------------------------------ the app's list of chats and its live processes
def app_files():
    la = os.environ.get("LOCALAPPDATA") or ""
    out = glob.glob(os.path.join(la, "Claude-Data", "*", "claude-code-sessions", "*", "*", "local_*.json"))
    return out or glob.glob(os.path.join(os.environ.get("APPDATA") or "", "Claude", "claude-code-sessions", "*", "*", "local_*.json"))


def app_chat(p):
    j = read_json(p)
    if not isinstance(j, dict) or not UUID.match(str(j.get("cliSessionId") or "")) or not j.get("sessionId"):
        return None
    cwd = j.get("originCwd") or j.get("cwd") or ""
    if not re.match(r"^([A-Za-z]:\\|\\\\)", cwd):        # over SSH / in the cloud: not on this disk
        return None
    return {"app_id": j["sessionId"], "sid": j["cliSessionId"], "title": j.get("title") or "", "cwd": cwd,
            "archived": bool(j.get("isArchived")), "model": j.get("model") or "", "effort": j.get("effort") or "",
            "parent": str((j.get("spawnedFrom") or {}).get("sessionId") or "") if isinstance(j.get("spawnedFrom"), dict) else "",
            "prior": [x for x in j.get("priorCliSessionIds") or [] if isinstance(x, str) and x != j["cliSessionId"]],
            "created": (j.get("createdAt") or 0) / 1000, "updated": (j.get("lastActivityAt") or 0) / 1000}


def live():
    """{session: {pid, status, start}} of the app's own processes (VG's runs are not the app's)."""
    out = {}
    for p in glob.glob(os.path.join(LIVE, "*.json")):
        j = read_json(p) or {}
        if j.get("entrypoint") == "claude-desktop" and j.get("sessionId") and alive(j.get("pid"), j.get("procStart")):
            out[j["sessionId"]] = {"pid": j["pid"], "status": j.get("status") or "", "start": j.get("procStart")}
    return out


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    k.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    k.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    k.GetProcessTimes.argtypes = (ctypes.c_void_p,) + (ctypes.POINTER(ctypes.c_uint64),) * 4
    return k


def alive(pid, start=None):
    """The process runs, and it is the same one (Windows gives old numbers to new programs)."""
    k = _k32()
    h = k.OpenProcess(0x1000, 0, int(pid or 0))
    if not h:
        return False
    try:
        code, t = ctypes.c_uint32(), [ctypes.c_uint64() for _ in range(4)]
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:
            return False
        if start and k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            # procStart counts from year 1 or from 1601, whole or cut: the last digits of the tick count are enough
            return str(start)[-12:-2] == str(t[0].value)[-12:-2] or _same_tick(start, t[0].value)
        return True
    finally:
        k.CloseHandle(h)


def _same_tick(start, filetime):
    try:
        return abs(int(start) - (int(filetime) + 504911232000000000)) < 10 ** 7
    except ValueError:
        return False


def children(pid):
    ps = ("Get-CimInstance Win32_Process -Filter 'ParentProcessId=%d' | ForEach-Object { $_.Name + '|' + $_.CommandLine }" % int(pid))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                       errors="replace", timeout=40)
    if r.returncode:
        return ["?"]
    return [x for x in r.stdout.splitlines() if x.strip() and not x.lower().startswith("conhost.exe|")
            and "--ant-search-server" not in x]


def free(sid):
    p = live().get(sid)
    if not p:
        return "none"
    if p["status"] != "idle":
        return "busy"
    if children(p["pid"]):                      # something it started still runs (a render): ending it would lose that
        return "tasks"
    p = live().get(sid)                         # and once more: the person may have just sent something there
    if not p:
        return "none"
    if p["status"] != "idle":
        return "busy"
    k = _k32()
    h = k.OpenProcess(0x0001 | 0x1000, 0, p["pid"])
    if not h:
        return "none"
    try:
        k.TerminateProcess(h, 0)
    finally:
        k.CloseHandle(h)
    for _ in range(30):
        if not alive(p["pid"], p["start"]):
            return "freed"
        time.sleep(0.1)
    return "busy"


def find_talk(sid):
    hit = glob.glob(os.path.join(glob.escape(PROJECTS), "*", sid + ".jsonl")) if UUID.match(str(sid)) else []
    return max(hit, key=os.path.getmtime) if hit else None


# ------------------------------------------------------------------ the loop
def loop(out):
    me = f"{os.getpid()}-{time.time()}"
    os.makedirs(out, exist_ok=True)
    write_json(os.path.join(out, "owner.json"), me)
    try:
        ctypes.windll.kernel32.SetPriorityClass(ctypes.c_void_p(-1), 0x4000)       # below normal: never in the way
    except (AttributeError, OSError):
        pass
    talks, meta, sent, kept, beat, beat_t, last = {}, {}, {}, 0.0, None, time.time(), None
    carry = None
    try:
        import cc_carry
        carry = cc_carry.Carry(out, {"read_json": read_json, "write_json": write_json, "find": find_talk, "free": free,
                                     "projects": PROJECTS, "cache": CACHE})
    except Exception as e:  # noqa: BLE001
        write_json(os.path.join(out, "carry.json"), {"error": f"{type(e).__name__}: {e}"})
    while True:
        b = read_json(os.path.join(out, "beat"))
        if b != beat:
            beat, beat_t = b, time.time()
        if time.time() - beat_t > BEAT_DEAD or read_json(os.path.join(out, "owner.json"), me) != me:
            break
        chats = []
        for p in app_files():
            try:
                m = os.path.getmtime(p)
            except OSError:
                continue
            if meta.get(p, (0,))[0] != m:
                c = app_chat(p)
                if c is None and p in meta and read_json(p) is None:      # caught half-written: the old one will do
                    c = meta[p][1]
                    m = 0
                meta[p] = (m, c)
            if meta[p][1]:
                chats.append(meta[p][1])
        chats.sort(key=lambda c: c["updated"], reverse=True)              # today's chats first
        now_live, index = live(), []
        if carry:
            carry.feed(chats, now_live)
        for c in chats:
            row = dict(c, status="", act="", rev="")
            if not c["archived"]:
                t = talks.get(c["app_id"])
                if not t or t.sid != c["sid"]:
                    t = talks[c["app_id"]] = Talk(c["sid"])
                new = t.update()
                if not t.path:
                    continue
                if new or c["app_id"] not in sent:
                    msgs, act = t.messages()
                    users = [i for i, x in enumerate(msgs) if x.get("pics")]
                    fresh = set(users[-IMG_TURNS:])
                    for i, x in enumerate(msgs):
                        n, off = x.pop("pics", 0), x.pop("off", None)
                        if n and i in fresh:
                            x["img"] = t.pictures(off, x["key"], out)
                    rev = hashlib.sha1(json.dumps(msgs, ensure_ascii=False).encode()).hexdigest()[:16]
                    if sent.get(c["app_id"], ("",))[0] != rev:
                        write_json(os.path.join(out, c["app_id"] + ".json"), {"rev": rev, "msgs": msgs})
                    sent[c["app_id"]] = (rev, act, len(msgs))
                row["rev"], row["act"], row["n"] = sent[c["app_id"]]
                row["status"] = now_live.get(c["sid"], {}).get("status", "")
                if len(index) % 10 == 9 and last is None:       # the first pass takes a while: show what is there
                    write_json(os.path.join(out, "index.json"), {"full": False, "chats": index + [row]})
            index.append(row)
        sig = json.dumps(index, ensure_ascii=False)
        if sig != last:
            write_json(os.path.join(out, "index.json"), {"full": True, "chats": index})
            last = sig
        if time.time() - kept > 60:
            for t in talks.values():
                t.keep()
            kept = time.time()
        time.sleep(EVERY)


def main(a):
    if a[:1] == ["loop"] and len(a) == 2:
        loop(a[1])
    elif a[:1] == ["free"] and len(a) == 2 and UUID.match(a[1]):
        print("VG_FREE", free(a[1]))
    elif a[:1] == ["open"] and len(a) == 2 and UUID.match(a[1]):
        os.startfile("claude://resume?session=" + a[1])
        print("VG_OPEN ok")
    else:
        print("usage: loop <dir> | free <session> | open <session>")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
