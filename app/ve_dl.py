"""VE download engine: list remote files (Yandex Disk public links, Google Drive files, Dropbox, direct URLs)
and download them with resumable HTTP Range requests that survive network/VPN drops, sleep and drive unmounts.

Pure python + requests. The caller passes a `ctl` object with:
  ctl.wait_ok()          -> blocks while the job is paused / drive is missing; raises Cancelled when cancelled
  ctl.cancelled()        -> bool
  ctl.note(text|None)    -> short status line shown on the card ("Нет сети, жду…")
  ctl.kick_id()          -> int that changes when the system wakes up (forces reconnect)
"""
from __future__ import annotations

import os
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

import requests

YA_API = "https://cloud-api.yandex.net/v1/disk/public/resources"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) VG/1.0"
JUNK = re.compile(r"(^\.|^Thumbs\.db$|^desktop\.ini$|\.(tmp|part|crdownload)$)", re.I)
CHUNK = 1 << 20
CONNECT_TIMEOUT, READ_TIMEOUT = 12, 30


class Cancelled(Exception):
    pass


class FatalError(Exception):
    """A problem that retrying will not fix (bad link, file removed…)."""


@dataclass
class RemoteFile:
    rel: str                 # path relative to Исходники/ (keeps the remote folder structure)
    size: int | None
    source: str              # "yandex" | "http"
    url: str = ""            # direct URL for http sources
    public_key: str = ""     # yandex
    path: str = ""           # yandex path inside the public resource
    md5: str = ""
    extra: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return {"rel": self.rel, "size": self.size, "source": self.source, "url": self.url,
                "public_key": self.public_key, "path": self.path, "md5": self.md5}

    @staticmethod
    def from_json(d: dict) -> "RemoteFile":
        return RemoteFile(rel=d["rel"], size=d.get("size"), source=d["source"], url=d.get("url", ""),
                          public_key=d.get("public_key", ""), path=d.get("path", ""), md5=d.get("md5", ""))


# ------------------------------------------------------------------ link kinds
def kind_of(url: str) -> str:
    h = urllib.parse.urlparse(url).netloc.lower()
    if any(x in h for x in ("disk.yandex.", "yadi.sk", "disk.360.yandex.")):
        return "yandex"
    if "drive.google.com" in h or "docs.google.com" in h or "drive.usercontent.google.com" in h:
        return "gdrive"
    if "dropbox.com" in h:
        return "dropbox"
    return "http"


def safe_name(name: str) -> str:
    bad = r'[\x00-\x1f/\\:*?"<>|]' if os.name == "nt" else r'[\x00-\x1f/\\:]'   # Windows forbids more characters
    name = re.sub(bad, "_", name).strip().strip(".").strip()
    return name[:200] or "file"


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    return s


def _retrying(ctl, fn, what: str, progress=None):
    """Run fn() until it succeeds; network errors wait and retry forever, FatalError propagates.
    progress(): optional counter; when it moved since the last failure the back-off starts over."""
    delay = 1.0
    mark = progress() if progress else None
    while True:
        ctl.wait_ok()
        try:
            r = fn()
            ctl.note(None)
            return r
        except (FatalError, Cancelled):
            raise
        except Exception as exc:  # noqa: BLE001 — network, DNS, TLS, 5xx, disk I/O…
            if isinstance(exc, OSError) and not isinstance(exc, requests.RequestException) and not ctl.drive_ok():
                ctl.note("Диск отключён, жду подключения…")
            elif isinstance(exc, requests.exceptions.SSLError) or "SSL" in str(exc):
                ctl.note(f"Сайт не отвечает ({what}) — возможно, мешает VPN. Продолжу сам, как появится связь")
            else:
                ctl.note(f"Нет связи ({what}), повторю сам…")
            if progress and progress() != mark:
                mark, delay = progress(), 1.0
            _sleep(ctl, delay)
            delay = min(delay * 1.6, 20.0)
            if os.environ.get("VG_DEBUG"):
                print("[ve-dl] retry", what, exc, flush=True)


def _sleep(ctl, sec: float) -> None:
    end = time.time() + sec
    k = ctl.kick_id()
    while time.time() < end:
        if ctl.cancelled():
            raise Cancelled()
        if ctl.kick_id() != k:
            return
        time.sleep(0.25)


# ------------------------------------------------------------------ listing
def _ya_get(sess, params: dict) -> dict:
    r = sess.get(YA_API, params=params, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    if r.status_code == 404:
        raise FatalError("Яндекс Диск: ссылка не найдена или файлы удалены")
    if r.status_code == 403:
        raise FatalError("Яндекс Диск: нет доступа по ссылке (она закрыта или приватная)")
    if r.status_code >= 500 or r.status_code == 429:
        raise IOError(f"yandex {r.status_code}")
    r.raise_for_status()
    return r.json()


def list_yandex(url: str, ctl, sess=None) -> list[RemoteFile]:
    sess = sess or _session()
    out: list[RemoteFile] = []

    def walk(path: str | None, prefix: str) -> None:
        offset = 0
        while True:
            params = {"public_key": url, "limit": 200, "offset": offset,
                      "fields": "type,name,size,md5,path,_embedded.items.type,_embedded.items.name,"
                                "_embedded.items.size,_embedded.items.md5,_embedded.items.path,_embedded.total"}
            if path:
                params["path"] = path
            d = _retrying(ctl, lambda: _ya_get(sess, params), "список файлов")
            if d.get("type") == "file":
                out.append(RemoteFile(rel=safe_name(d.get("name") or "file"), size=d.get("size"), source="yandex",
                                      public_key=url, path=d.get("path") or "", md5=d.get("md5") or ""))
                return
            emb = d.get("_embedded") or {}
            items = emb.get("items") or []
            for it in items:
                name = safe_name(it.get("name") or "")
                if JUNK.search(name):
                    continue
                if it.get("type") == "dir":
                    walk(it.get("path"), f"{prefix}{name}/")
                else:
                    out.append(RemoteFile(rel=prefix + name, size=it.get("size"), source="yandex",
                                          public_key=url, path=it.get("path") or "", md5=it.get("md5") or ""))
            offset += len(items)
            if not items or offset >= int(emb.get("total") or 0):
                return

    walk(None, "")
    return out


def _gdrive_id(url: str) -> tuple[str | None, bool]:
    m = re.search(r"/folders/([\w-]+)", url)
    if m:
        return m.group(1), True
    m = re.search(r"/d/([\w-]+)", url) or re.search(r"[?&]id=([\w-]+)", url)
    return (m.group(1) if m else None), False


def _filename_from(resp, fallback: str) -> str:
    cd = resp.headers.get("content-disposition") or ""
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd, re.I)
    if m:
        return safe_name(urllib.parse.unquote(m.group(1)))
    m = re.search(r'filename="?([^";]+)"?', cd, re.I)
    if m:
        try:
            return safe_name(m.group(1).encode("latin-1").decode("utf-8"))
        except Exception:
            return safe_name(m.group(1))
    return safe_name(fallback)


def _probe_http(url: str, ctl, sess) -> RemoteFile:
    def go():
        r = sess.get(url, stream=True, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT), headers={"Range": "bytes=0-0"},
                     allow_redirects=True)
        try:
            if r.status_code in (401, 403, 404, 410):
                raise FatalError(f"Ссылка не открывается (HTTP {r.status_code})")
            if r.status_code >= 500 or r.status_code == 429:
                raise IOError(f"http {r.status_code}")
            ctype = (r.headers.get("content-type") or "").lower()
            if "text/html" in ctype:
                raise FatalError("По ссылке открывается страница, а не файл")
            size = None
            cr = r.headers.get("content-range")
            if cr and "/" in cr and cr.rsplit("/", 1)[1].isdigit():
                size = int(cr.rsplit("/", 1)[1])
            elif r.headers.get("content-length", "").isdigit() and r.status_code == 200:
                size = int(r.headers["content-length"])
            path_name = urllib.parse.unquote(Path(urllib.parse.urlparse(r.url).path).name) or "file"
            return RemoteFile(rel=_filename_from(r, path_name), size=size, source="http", url=url)
        finally:
            r.close()
    return _retrying(ctl, go, "ссылка")


GD_ENTRY = re.compile(r'<div class="flip-entry" id="entry-([\w-]+)".*?<a href="([^"]+)".*?class="flip-entry-title">([^<]*)<', re.S)


def list_gdrive_folder(fid: str, ctl, sess, prefix: str = "", depth: int = 0) -> list[RemoteFile]:
    """Public Google Drive folder via its embedded view page (no API key). Sizes come from a 1-byte Range probe."""
    import html as _html

    def page():
        r = sess.get("https://drive.google.com/embeddedfolderview", params={"id": fid},
                     timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        if r.status_code in (403, 404):
            raise FatalError("Google Drive: папка закрыта или не найдена (нужен доступ «всем, у кого есть ссылка»)")
        if r.status_code >= 400:
            raise IOError(f"gdrive {r.status_code}")
        return r.text
    text = _retrying(ctl, page, "список Google Drive")
    out: list[RemoteFile] = []
    for eid, href, title in GD_ENTRY.findall(text):
        name = safe_name(_html.unescape(title))
        if JUNK.search(name):
            continue
        if "/folders/" in href:
            if depth < 8:
                out += list_gdrive_folder(eid, ctl, sess, f"{prefix}{name}/", depth + 1)
            continue
        direct = f"https://drive.usercontent.google.com/download?id={eid}&export=download&confirm=t"
        f = _probe_http(direct, ctl, sess)
        f.rel = prefix + name
        out.append(f)
    if not out and depth == 0 and "flip-entry" not in text:
        raise FatalError("Google Drive: не получилось прочитать папку")
    return out


def list_remote(url: str, ctl) -> list[RemoteFile]:
    sess = _session()
    k = kind_of(url)
    if k == "yandex":
        return list_yandex(url, ctl, sess)
    if k == "gdrive":
        fid, folder = _gdrive_id(url)
        if not fid:
            raise FatalError("Не понял ссылку Google Drive")
        if folder:
            return list_gdrive_folder(fid, ctl, sess)
        direct = f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
        return [_probe_http(direct, ctl, sess)]
    if k == "dropbox":
        u = re.sub(r"([?&])dl=0", r"\1dl=1", url)
        if "dl=1" not in u:
            u += ("&" if "?" in u else "?") + "dl=1"
        return [_probe_http(u, ctl, sess)]
    return [_probe_http(url, ctl, sess)]


# ------------------------------------------------------------------ downloading
def _ya_href(sess, f: RemoteFile) -> str:
    params = {"public_key": f.public_key}
    if f.path:
        params["path"] = f.path
    r = sess.get(YA_API + "/download", params=params, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    if r.status_code == 404:
        raise FatalError(f"Яндекс Диск: файл {f.rel} больше недоступен")
    if r.status_code in (403, 429) or r.status_code >= 500:
        # 403 here is usually "download limit exceeded" for popular public links: wait and retry
        raise IOError(f"yandex href {r.status_code}")
    r.raise_for_status()
    return r.json()["href"]


def direct_url(f: RemoteFile) -> str:
    """A URL ffmpeg can read the file from (Yandex: a fresh download href)."""
    if f.source == "yandex":
        for i in range(4):
            try:
                return _ya_href(_session(), f)
            except IOError:
                time.sleep(3 * (i + 1))
        raise FatalError(f"Яндекс Диск не отдаёт {f.rel}")
    return f.url


class Progress:
    """Thread-safe per-file byte counters with a smoothed speed for ETA."""

    def __init__(self, total: int):
        self.total = total
        self.files: dict[str, int] = {}
        self.lock = threading.Lock()
        self.speed = 0.0
        self._t, self._d = time.time(), 0

    @property
    def done(self) -> int:
        with self.lock:
            return sum(self.files.values())

    def set_file(self, rel: str, n: int) -> None:
        with self.lock:
            old = self.files.get(rel, 0)
            self.files[rel] = n
            self._d += n - old

    def add(self, rel: str, n: int) -> None:
        with self.lock:
            self.files[rel] = self.files.get(rel, 0) + n
            now = time.time()
            dt = now - self._t
            if dt >= 1.0:
                cur = sum(self.files.values())
                inst = max(0.0, (cur - self._d) / dt)
                self.speed = inst if self.speed == 0 else self.speed * 0.75 + inst * 0.25
                self._t, self._d = now, cur

    def idle(self) -> None:
        with self.lock:
            self._t, self._d = time.time(), sum(self.files.values())
            self.speed = 0.0


def download_file(f: RemoteFile, dest_dir: Path, ctl, prog: Progress) -> Path:
    """Download one file to dest_dir/f.rel via dest/.rel.part with Range resume. Returns final path."""
    final = dest_dir / f.rel
    part = final.with_name(final.name + ".part")
    if final.exists() and (f.size is None or final.stat().st_size == f.size):
        prog.set_file(f.rel, final.stat().st_size)
        return final
    sess = _session()
    href_cache: dict = {}

    def href() -> str:
        if f.source == "yandex":
            if not href_cache.get("u") or time.time() - href_cache.get("t", 0) > 1800:
                href_cache["u"] = _ya_href(sess, f)
                href_cache["t"] = time.time()
            return href_cache["u"]
        return f.url

    def attempt() -> bool:
        ctl.wait_ok()
        final.parent.mkdir(parents=True, exist_ok=True)
        have = part.stat().st_size if part.exists() else 0
        if f.size is not None and have > f.size:
            part.unlink()
            have = 0
        prog.set_file(f.rel, have)
        if f.size is not None and have == f.size:
            return True
        headers = {"Range": f"bytes={have}-"} if have else {}
        u = href()
        r = sess.get(u, stream=True, headers=headers, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        try:
            if r.status_code in (403, 410) and f.source == "yandex":
                href_cache.clear()
                raise IOError("href expired")
            if r.status_code == 416:
                if f.size is None:
                    return True
                part.unlink(missing_ok=True)
                prog.set_file(f.rel, 0)
                raise IOError("range not satisfiable")
            if r.status_code == 404:
                raise FatalError(f"Файл {f.rel} не найден по ссылке")
            if r.status_code >= 400:
                raise IOError(f"http {r.status_code}")
            mode = "ab"
            if have and r.status_code != 206:  # server ignored Range: start over
                have, mode = 0, "wb"
                prog.set_file(f.rel, 0)
            kick = ctl.kick_id()
            with open(part, mode) as out:
                for chunk in r.iter_content(CHUNK):
                    if ctl.cancelled():
                        raise Cancelled()
                    if ctl.paused() or ctl.kick_id() != kick:
                        return False  # stop streaming; wait_ok() on the next attempt
                    if not chunk:
                        continue
                    out.write(chunk)
                    prog.add(f.rel, len(chunk))
            got = part.stat().st_size
            if f.size is not None and got < f.size:
                raise IOError("connection closed early")
            return True
        finally:
            r.close()

    while True:
        ok = _retrying(ctl, attempt, f.rel, progress=lambda: part.stat().st_size if part.exists() else 0)
        if ok:
            break
    part.replace(final)
    return final
