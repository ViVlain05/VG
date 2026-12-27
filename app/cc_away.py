"""Chats and folders that live inside the Windows VM, with Windows switched off (Dima, 2026-12-25: «мне нужно, чтобы, не
запуская виртуалку, я мог так же работать с этим всем»).

While Windows runs, app/cc_carry.py (there) keeps copies of its folders in ~/VG-projects and the live end of every
conversation in ~/.vg_llm/mirror/tail. When a message is sent and Windows is off:
  use()      -> yes: Claude thinks on the home PC (own VPN), its hands are the bridge on this Mac, in the copy of the folder
  take()     the conversation goes there (once), and Claude is told where the files are now
  collect()  after the turn: the new part of the conversation comes back to the Mac
  home()     Windows runs again: the new part goes into the same conversation there, files too, before anything else is said
c["away"] = {base: last row of the conversation in Windows, n: rows sent, got: collected, t} while a chat is ahead of Windows."""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .common import HOME, IS_WIN, log, read_json, write_json

NOTE = """Windows (виртуальная машина), где шёл этот разговор, сейчас выключена. Ты работаешь на сервере, а файлы пользователя лежат на его Mac.
Рабочая папка теперь: {mac}{was}
• Со всеми файлами проекта работай ТОЛЬКО инструментами mcp__vg__* (run, read_file, write_file, list_dir) и передавай cwd="{mac}". Bash, Edit, Write здесь отключены; Read видит только сервер (приложенные к сообщению файлы).
• На Mac команды bash/zsh, не PowerShell. Программ из Windows там нет (Premiere для Windows, .exe). Если без Windows не обойтись, скажи прямо.
• Пути {win_eg} из разговора переводи в папку на Mac. Когда Windows включится, все изменения сами появятся там.
• Скопированы не все служебные папки: .git, node_modules и venv остались в Windows.{extra}"""

NOT_THERE = "Bash,Edit,Write,NotebookEdit,Glob,Grep,Monitor"        # these see the server's disk, the files are here


def folder() -> Path:
    from . import cc_mirror
    return cc_mirror.folder()


_c: dict = {"t": 0.0, "v": {}}


def carry() -> dict:
    if time.time() - _c["t"] > 3:
        _c.update(t=time.time(), v=read_json(folder() / "carry.json", {}) or {})
    return _c["v"]


def folders() -> list[dict]:
    return [f for f in carry().get("folders") or [] if not f.get("extra")]


def _in(win: str, root: str) -> str | None:
    a, b = win.replace("/", "\\").rstrip("\\"), root.rstrip("\\")
    if a.lower() == b.lower():
        return ""
    return a[len(b) + 1:] if a.lower().startswith(b.lower() + "\\") else None


def _mac_of(f: dict) -> Path:
    return HOME / "VG-projects" / re.split(r"[\\/]", f["mac"])[-1]


def to_mac(p: str) -> str:
    r"""C:\Users\me\Music\X\a.txt -> its copy ~/VG-projects/X/a.txt; \\Mac\Home\a, Y:\a -> ~/a; anything else as it is."""
    s = str(p or "")
    if IS_WIN or not re.match(r"^([A-Za-z]:[\\/]|\\\\(?:Mac|psf)\\)", s, re.I):
        return s
    if s.startswith("\\\\"):
        from . import cc_mirror
        return cc_mirror.mac_path(s)
    if s[:2].upper() == "Y:":
        return str(HOME / s[3:].replace("\\", "/"))
    for f in folders():
        rel = _in(s, f["win"])
        if rel is not None:
            return str(_mac_of(f) / rel.replace("\\", "/")) if rel else str(_mac_of(f))
    return s


def _ready_folder(c: dict) -> tuple[Path | None, dict | None]:
    from . import cc
    cwd = str(c.get("cwd") or "")
    if not cc.is_win(cwd):
        p = Path(cwd).expanduser() if cwd else HOME
        return (p if p.is_dir() else None), None
    for f in folders():
        rel = _in(cwd, f["win"])
        if rel is not None and f.get("ready"):
            p = _mac_of(f) / rel.replace("\\", "/")
            return (p if p.is_dir() else None), f
    return None, None


def _vm_on() -> bool:
    from . import ve_llm
    return (ve_llm.vm_pick() or {}).get("state") == "running"


def able() -> bool:
    from . import bridge, cc_mirror, devices
    return cc_mirror.available() and bridge.enabled() and "pc" in devices.known()


def use(c: dict | None) -> bool:
    """This turn goes to the server because Windows is off."""
    if not c or c.get("hidden") or not able() or _vm_on():
        return False
    return bool(_ready_folder(c)[0])


def why_not(c: dict | None) -> str:
    from . import bridge, cc
    t = "В очереди: виртуалка с Windows выключена"
    if c and not bridge.enabled():
        return t + ". Чтобы работать без неё, включи в Настройках «Claude работает на этом компьютере»"
    if c and cc.is_win(c.get("cwd")) and not _ready_folder(c)[0]:
        return t + ", а эта папка ещё не скопирована на Mac"
    return t


def ready() -> bool:
    from . import cc
    return _vm_on() or cc._wait_ready("pc_vpn")


# ------------------------------------------------------------------ the server side (vgcc-turn --session-put / --session-get)
def _ssh(*a: str) -> list[str]:
    from . import cc
    return cc.PC_SSH[:1] + (["-C"] if cc.PC_SSH[0] == "ssh" else []) + cc.PC_SSH[1:] + list(a)


def _put(cid: str, sid: str, p: Path) -> None:
    from . import cc
    with open(p, "rb") as f:
        r = subprocess.run(_ssh("--session-put", cid, sid), stdin=f, capture_output=True, timeout=600)
    if r.returncode or b'"ok":true' not in r.stdout:
        raise cc.PcError("Не получилось перенести разговор на сервер: "
                         + ((r.stderr or r.stdout).decode("utf-8", "replace").strip()[-160:] or "нет связи"))


def _get(cid: str, sid: str) -> list[dict] | None:
    r = subprocess.run(_ssh("--session-get", cid, sid), stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
    if r.returncode:
        log("[away] get:", r.returncode, (r.stderr or b"").decode("utf-8", "replace").strip()[-200:])
        return None
    out = []
    for ln in r.stdout.splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def _missing(c: dict, ts: str) -> str:
    """Answers VG has but the saved end of the conversation doesn't (Windows went off within a minute of them)."""
    from . import cc
    from .cc_win import stamp
    t = stamp(ts)
    late = [m for m in cc.messages(c["id"]) if m.get("role") in ("user", "assistant") and (m.get("ts") or 0) > t + 90
            and m.get("id") != c.get("pending") and (m.get("text") or "").strip()]
    if not t or not any(m["role"] == "assistant" for m in late):
        return ""
    body = "\n\n".join(("Пользователь: " if m["role"] == "user" else "Ты: ") + m["text"] for m in late)[-40_000:]
    return f"(Последние сообщения, которые не успели сохраниться в этой сессии:)\n<history>\n{body}\n</history>"


def take(c: dict) -> tuple[dict, str, str]:
    """Before the turn: (the chat as it goes there, what Claude is told, what to put before the message)."""
    from . import cc
    mac, f = _ready_folder(c)
    if not mac:
        raise cc.PcError("Папка этого чата ещё не скопирована на Mac")
    before, sid = "", c.get("session_id")
    if not c.get("away"):
        a = {"base": None, "t": time.time(), "got": True}
        if sid:
            tail, meta = folder() / "tail" / f"{sid}.jsonl", read_json(folder() / "tail" / f"{sid}.json", None)
            if meta and tail.is_file():
                _put(c["id"], sid, tail)
                a["base"] = meta.get("base")
                before = _missing(c, meta.get("ts") or "")
            else:                         # never saved: the talk goes as text and becomes a chat of its own
                hist = "\n\n".join(("Пользователь: " if m["role"] == "user" else "Ты: ") + m["text"] for m in cc.messages(c["id"])
                                   if m.get("role") in ("user", "assistant") and m.get("text") and m.get("id") != c.get("pending"))
                before = f"Продолжение нашего разговора. Переписка до этого:\n<history>\n{hist[-cc.REHIST_MAX:]}\n</history>" if hist else ""
                a["own"] = True
                cc._update_chat(c["id"], lambda x: [x.pop(k, None) for k in ("app_id", "app_rev", "app_title", "app_arch", "app_open")])
                sid = None
        cc._update_chat(c["id"], lambda x: x.update(away=a, session_id=sid))
        c = {**c, "away": a, "session_id": sid}
        log("[away] chat goes to the server:", c["id"], "with its session" if sid else "as a new one")
    ex, cl = "", HOME / "VG-projects" / ".claude"
    if f:
        mem = cl / "memory" / mac.relative_to(HOME / "VG-projects").parts[0]
        if (mem / "MEMORY.md").is_file():
            ex += f"\n• Твоя память об этом проекте: {mem}/MEMORY.md. Прочитай её в начале и дописывай туда же."
        if (cl / "CLAUDE.md").is_file():
            ex += f"\n• Общие правила пользователя: {cl}/CLAUDE.md."
        if (cl / "skills").is_dir():
            ex += f"\n• Скиллы: {cl}/skills/<имя>/SKILL.md. Если задача про скилл, прочитай его там."
    note = NOTE.format(mac=mac, was=f" (в разговоре это {c['cwd']})" if f else "", win_eg=(f or {}).get("win") or r"C:\…", extra=ex)
    return c, note, before


def collect(cid: str) -> bool:
    """After the turn: what was said there comes to the Mac, ready for Windows."""
    from . import cc
    c = cc._chat(cc.load(), cid)
    a, sid = (c or {}).get("away"), (c or {}).get("session_id")
    if not a or not sid:
        return True
    try:
        rows = _get(cid, sid)
    except (OSError, subprocess.SubprocessError) as e:
        log("[away] collect:", e)
        rows = None
    if rows is None:
        cc._update_chat(cid, lambda x: x.get("away") and x["away"].update(got=False))
        return False
    at = next((i for i in range(len(rows) - 1, -1, -1) if a.get("base") and rows[i].get("uuid") == a["base"]), None)
    if a.get("base") and at is None:            # the last row was one Claude doesn't need: count from the rows that were sent
        sent = {json.loads(x).get("uuid") for x in (folder() / "tail" / f"{sid}.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()}
        at = max((i for i, r in enumerate(rows) if r.get("uuid") in sent), default=-1)
    new = [r for r in rows[(at if at is not None else -1) + 1:]]
    t = uuid.uuid4().hex[:12]
    if cc.is_win(c.get("cwd")) or a.get("base"):
        (folder() / "hold").mkdir(parents=True, exist_ok=True)
        write_json(folder() / "hold" / f"{sid}.json", {"sid": sid, "base": a.get("base"), "cwd": c["cwd"] if cc.is_win(c.get("cwd")) else "",
                                                       "t": t, "lines": new})
    cc._update_chat(cid, lambda x: x.get("away") and x["away"].update(got=True, t=time.time(), tok=t))
    log(f"[away] {len(new)} new rows of {cid} are on the Mac")
    return True


# ------------------------------------------------------------------ Windows is on again
def settled(c: dict) -> bool:
    return not _vm_on() or not home(c)


_home_lock = threading.Lock()


def home(c: dict) -> str | None:
    """None = Windows has everything that was done without it; else why the message waits."""
    from . import cc
    with _home_lock:
        c = cc._chat(cc.load(), c.get("id")) or {}
        a, sid = c.get("away"), c.get("session_id")
        if not a:
            return None
        if not sid:
            cc._update_chat(c["id"], lambda x: x.pop("away", None))
            return None
        if not a.get("got") and not collect(c["id"]):
            return "Жду сервер: там последние ответы этого чата"
        c = cc._chat(cc.load(), c["id"]) or {}
        a = c.get("away") or {}
        hold, back, done = (folder() / d / f"{sid}.{x}" for d, x in (("hold", "json"), ("back", "json"), ("back", "done")))
        r = read_json(done, None)
        if isinstance(r, dict) and r.get("t") == a.get("tok"):
            if cc.is_win(c.get("cwd")) and carry().get("req") != a["tok"]:
                if read_json(folder() / "sync_req.json", None) != a["tok"]:
                    write_json(folder() / "sync_req.json", a["tok"])
                return "Переношу файлы обратно в Windows"
            split = r.get("r") != "ok"

            def fin(x: dict) -> None:
                x.pop("away", None)
                x.pop("app_rev", None)
                if split:                           # something else was said in Windows meanwhile: both talks stay, as two chats
                    for k in ("app_id", "app_title", "app_arch", "app_open", "imported"):
                        x.pop(k, None)
                    x["title"] = (x.get("title") or "Чат")[:66] + " (без Windows)"
                    x["session_id"], x["rehist"] = None, True
            cc._update_chat(c["id"], fin)
            for p in (hold, done):
                p.unlink(missing_ok=True)
            log("[away] back in Windows:", c["id"], r.get("r"))
            return None
        if hold.is_file() and not back.is_file():
            back.parent.mkdir(parents=True, exist_ok=True)
            done.unlink(missing_ok=True)
            write_json(back, read_json(hold, {}))
        elif not hold.is_file():                    # a new talk in a Mac folder: it stays on the server
            cc._update_chat(c["id"], lambda x: x.update(device="pc"))
            return "Этот чат живёт на сервере"
        return "Переношу ответы обратно в Windows"


_t: dict = {"want": None, "t": 0.0}


def tick() -> None:
    """From the mirror's loop: tell Windows which of VG's chats to save; bring finished chats home as soon as it runs."""
    if time.time() - _t["t"] < 5:
        return
    _t["t"] = time.time()
    from . import cc, cc_mirror
    if not cc_mirror.available():
        return
    s = cc.load()
    mine = [c for c in s["chats"] if cc.engine_of(c) == "claude" and c.get("device") not in ("pc", "hub") and not c.get("archived")
            and not c.get("hidden")]
    want = {"sids": sorted({c["session_id"] for c in mine if c.get("session_id")}),
            "cwds": sorted({c["cwd"] for c in mine if cc.is_win(c.get("cwd"))})}
    if want != _t["want"]:
        write_json(folder() / "want.json", want)
        _t["want"] = want
    if any(c.get("away") for c in mine) and _vm_on():
        for c in mine:
            th = cc._running.get(c["id"])
            if c.get("away") and not (th and th.is_alive()):
                home(c)
