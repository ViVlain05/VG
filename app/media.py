"""Media files in chats (CC + Local AI): find videos (also audio / images) an assistant message mentions or a turn
produced, and describe them for the in-chat player card. Paths are only ever existing regular files under the
user's own folders (home, /Volumes, /tmp) — the card streams them via /cc/api/media (HTTP Range) and the buttons
reveal / open them with macOS `open`."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

VIDEO = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
         ".mkv": "video/x-matroska", ".avi": "video/x-msvideo"}
AUDIO = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".aac": "audio/aac", ".flac": "audio/flac",
         ".ogg": "audio/ogg", ".opus": "audio/ogg"}
IMAGE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
MIME = {**VIDEO, **AUDIO, **IMAGE}
PLAYABLE = {".mp4", ".m4v", ".mov", ".webm", ".mp3", ".m4a", ".wav", ".aac", ".flac"}   # what WebKit plays itself
MAX_CARDS = 4
_EXT = "|".join(sorted((e[1:] for e in MIME), key=len, reverse=True))
_SPANS = [re.compile(r"\*\*([^*\n]{1,300}?)\*\*"), re.compile(r"`([^`\n]{1,400}?)`"), re.compile(r"«([^»\n]{1,300}?)»"),
          re.compile(r"\"([^\"\n]{1,300}?)\""), re.compile(r"\[[^\]\n]*\]\(([^)\n]{1,400})\)"),
          re.compile(r"'([^'\n]{1,300}?)'")]
_ABS = re.compile(r"(?:~|/(?:Users|Volumes|tmp|private|home))/[^\n`\"«»*<>|]*?\.(?:" + _EXT + r")(?![\w])", re.I)
_UNC = re.compile(r"\\\\Mac\\[^\n`\"«»*<>|]*?\.(?:" + _EXT + r")(?![\w])", re.I)     # \\Mac\Home\... (CC in the VM)
_BARE = re.compile(r"[\w\-.()#\[\]+,@&]+\.(?:" + _EXT + r")(?![\w])", re.I)
_EXT_AT = re.compile(r"\.(?:" + _EXT + r")(?![\w])", re.I)


def roots() -> list[Path]:
    out = [Path.home(), Path("/Volumes"), Path("/tmp"), Path("/private/tmp"), Path("/private/var/folders")]
    if os.name == "nt":                   # Windows: the user's drives
        out = [Path.home()] + [Path(f"{d}:\\") for d in "DEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{d}:\\")]
    return [Path(os.path.realpath(p)) for p in out]


def safe_path(raw: str, need_file: bool = True, media_only: bool = False) -> Path | None:
    """Canonical path if it's an existing regular file (or folder, need_file=False) inside the user's own folders."""
    if not raw or not isinstance(raw, str) or "\x00" in raw:
        return None
    p = Path(os.path.realpath(os.path.expanduser(raw.strip())))
    if not p.is_absolute():
        return None
    if not any(p == r or r in p.parents for r in roots()):
        return None
    try:
        if need_file and not p.is_file():
            return None
        if not need_file and not (p.is_file() or p.is_dir()):
            return None
    except OSError:
        return None
    if media_only and p.suffix.lower() not in MIME:
        return None
    return p


def kind(p: Path) -> str:
    e = p.suffix.lower()
    return "video" if e in VIDEO else "audio" if e in AUDIO else "image" if e in IMAGE else "file"


def info(p: Path) -> dict:
    st = p.stat()
    return {"path": str(p), "name": p.name, "size": st.st_size, "kind": kind(p), "mime": MIME.get(p.suffix.lower(), ""),
            "playable": p.suffix.lower() in PLAYABLE or kind(p) == "image", "mtime": st.st_mtime}


def _clean(s: str) -> str:
    s = s.strip().strip("<>").strip()
    if s.startswith("file://"):
        s = s[7:]
    return s.rstrip(".,;:!?)»\"'").strip() if not _EXT_AT.search(s[-6:] if len(s) > 6 else s) else s.strip()


def candidates(text: str) -> list[str]:
    """Strings in a message that may name a media file: emphasised/quoted spans, absolute paths, bare names, and
    names with spaces at the end of a line ("Сохранил: My clip (720p).mp4")."""
    out: list[str] = []
    if not text:
        return out
    for rx in _SPANS:
        out += [m.group(1) for m in rx.finditer(text) if _EXT_AT.search(m.group(1))]
    out += [m.group(0) for m in _ABS.finditer(text)]
    out += [m.group(0) for m in _UNC.finditer(text)]
    out += [m.group(0) for m in _BARE.finditer(text)]
    for line in text.splitlines():
        for m in _EXT_AT.finditer(line):
            head = line[:m.end()]
            words = head.split(" ")
            for k in range(2, min(len(words), 14) + 1):           # «Pinterest video #11 (720p).mp4» etc.
                out.append(" ".join(words[-k:]).lstrip(":—-–*•`«\"' "))
    seen, res = set(), []
    for c in out:
        c = _clean(c)
        if c and c not in seen and _EXT_AT.search(c):
            seen.add(c)
            res.append(c)
    return res


def host_path(guest: str) -> str | None:
    r"""Inverse of cc.guest_path: \\Mac\Home\a -> ~/a, \\Mac\AllFiles\x -> /x, \\Mac\DISK\x -> /Volumes/DISK/x."""
    g = guest.replace("/", "\\")
    m = re.match(r"^\\\\Mac\\([^\\]+)\\?(.*)$", g, re.I)
    if not m:
        return None
    share, rest = m.group(1), [x for x in m.group(2).split("\\") if x]
    if share.lower() == "home":
        return str(Path.home().joinpath(*rest))
    if share.lower() == "allfiles":
        return "/" + "/".join(rest)
    return str(Path("/Volumes", share, *rest))


def resolve(cand: str, cwd: str | None) -> Path | None:
    if cand.startswith("\\\\"):
        hp = host_path(cand)
        return safe_path(hp, media_only=True) if hp else None
    c = os.path.expanduser(cand)
    if not os.path.isabs(c):
        if not cwd:
            return None
        c = os.path.join(os.path.expanduser(cwd), c)
    return safe_path(c, media_only=True)


def find(text: str, cwd: str | None, extra: list[str] | None = None, since: float | None = None,
         limit: int = MAX_CARDS) -> list[str]:
    """Existing media files: named in the message text (any age), or in this turn's tool output / tool inputs
    (extra) when modified after `since` — so an `ls` of old videos doesn't turn into cards."""
    found: list[str] = []

    def add(p: Path | None, fresh_only: bool) -> None:
        if not p or str(p) in found or len(found) >= limit:
            return
        if fresh_only and since and p.stat().st_mtime < since - 5:
            return
        found.append(str(p))
    for c in candidates(text or ""):
        add(resolve(c, cwd), False)
    for t in extra or []:
        for c in candidates(t or ""):
            add(resolve(c, cwd), True)
    # longest-name wins: drop a path that is a suffix-match of a longer one already found (e.g. "(720p).mp4")
    return [p for p in found if not any(q != p and q.endswith(p) for q in found)]


def describe(paths: list[str]) -> list[dict]:
    out = []
    for raw in paths or []:
        p = safe_path(raw, media_only=True)
        if p:
            out.append(info(p))
    return out


def for_message(m: dict, cwd: str | None) -> list[dict]:
    """Stored media (from the turn) + whatever the text names, existing files only. Cheap: a few stat() calls."""
    if m.get("role") != "assistant":
        return []
    paths = list(m.get("media") or [])
    for p in find(m.get("text") or "", cwd):
        if p not in paths:
            paths.append(p)
    return describe(paths[:MAX_CARDS])


def with_media(msgs: list[dict], cwd: str | None) -> list[dict]:
    out = []
    for m in msgs:
        if m.get("role") == "assistant":
            md = for_message(m, cwd)
            m = dict(m)
            if md:
                m["media_info"] = md
        out.append(m)
    return out


def now() -> float:
    return time.time()
