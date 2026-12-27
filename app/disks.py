"""«Диски» (Dima, 2026-12-25): Yandex Disk, the server's drive and Google Drive (app/gdrive.py) as file managers side by side; files are
dragged from one to another. app/static/disks.js draws them.

Yandex -> server and back goes straight between them at the server's speed: this computer only asks Yandex for a one-time link
to the file and gives that link to the server. The Yandex sign-in never leaves this computer (SUP/disks/yandex.json, 0600).
Between other places the bytes pass through this computer.

Every copy survives anything (Dima, 2026-12-25): no internet, a VPN switched on, sleep, VG closed. What is left is kept in
SUP/disks/jobs.json, a file goes on from the byte where it stopped, in all directions. «Компьютер» is this computer's own files.

Sign-in: Yandex's own page in the browser, the person copies the code it shows (OAuth with PKCE, no secret in VG)."""
from __future__ import annotations

import base64
import calendar
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from flask import Blueprint, jsonify, request

from .common import HOME, IS_WIN, SUP, log, open_path, read_json, write_json

bp = Blueprint("disks", __name__)
DIR = SUP / "disks"
YA_F = DIR / "yandex.json"
YA_ID = "1a60e436f3264058a4757ea947b0a535"                                 # VG's app at oauth.yandex.ru (public by nature, not a secret)
YA_API = "https://cloud-api.yandex.net/v1/disk"
YA_AUTH = "https://oauth.yandex.ru"
YA_BACK = "https://oauth.yandex.ru/verification_code"
YA_SCOPE = "cloud_api:disk.read cloud_api:disk.write cloud_api:disk.info"
CHUNK = 1 << 20
JOBS: dict[str, dict] = {}
_pkce: dict = {}
_lock = threading.Lock()
_slots = threading.Semaphore(2)


class DiskError(RuntimeError):
    pass


class NetError(DiskError):
    """The connection's fault: a copy waits and goes on."""


class Stop(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _http(method: str, url: str, data=None, headers: dict | None = None, timeout: float = 40, follow: bool = True):
    r = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": "VG", **(headers or {})})
    return (urllib.request.urlopen if follow else urllib.request.build_opener(_NoRedirect).open)(r, timeout=timeout)


def join(d: str, name: str) -> str:
    return (d.rstrip("/") + "/" + name) if d != "/" else "/" + name


def parent(p: str) -> str:
    return p.rstrip("/").rsplit("/", 1)[0] or "/"


def base(p: str) -> str:
    return p.rstrip("/").rsplit("/", 1)[-1]


def human(n: float) -> str:
    n = max(0, n)
    return f"{n / 1e9:.1f} ГБ".replace(".", ",") if n >= 1e9 else f"{round(n / 1e6)} МБ"


def numbered(name: str, taken: set[str], is_dir: bool) -> str:
    """«file (2).mp4» when the name is taken (Windows and macOS compare without case)."""
    low = {t.lower() for t in taken}
    stem, ext = (name, "") if is_dir or "." not in name.lstrip(".") else (name.rsplit(".", 1)[0], "." + name.rsplit(".", 1)[1])
    n, out = 2, name
    while out.lower() in low:
        out = f"{stem} ({n}){ext}"
        n += 1
    return out


# ------------------------------------------------------------------ Yandex Disk
class Yandex:
    id, name = "yandex", "Яндекс Диск"
    pics: dict[str, str] = {}                                                # path -> Yandex's own small picture of the file

    def _t(self) -> dict:
        return read_json(YA_F, {}) or {}

    def on(self) -> bool:
        return bool(self._t().get("access_token"))

    def _token(self) -> str:
        t = self._t()
        if not t.get("access_token"):
            raise DiskError("Яндекс Диск не подключён")
        if t.get("until") and time.time() > t["until"] - 3 * 86400 and t.get("refresh_token") and time.time() > t.get("tried", 0) + 3600:
            try:
                _save_token(_token_req({"grant_type": "refresh_token", "refresh_token": t["refresh_token"]}))
                t = self._t()
            except DiskError as e:
                write_json(YA_F, {**t, "tried": time.time()})
                log("[disks] yandex refresh:", e)
        return t["access_token"]

    def call(self, method: str, path: str, /, *, _abs: bool = False, **q) -> dict:
        url = path if _abs else YA_API + path + ("?" + urllib.parse.urlencode(q) if q else "")
        if not url.startswith("https://cloud-api.yandex.net/"):
            raise DiskError("Яндекс ответил непонятно")
        for i in range(4):
            try:
                with _http(method, url, headers={"Authorization": "OAuth " + self._token(), "Accept": "application/json"}) as r:
                    return json.loads(r.read().decode("utf-8") or "{}")
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and i < 3:
                    time.sleep(1 + i * 2)
                    continue
                if e.code == 401:
                    YA_F.unlink(missing_ok=True)
                    raise DiskError("Яндекс просит войти заново") from None
                try:
                    j = json.loads(e.read().decode("utf-8"))
                except ValueError:
                    j = {}
                err = (NetError if e.code == 429 or e.code >= 500 and e.code != 507 else DiskError)({404: "На Яндекс Диске этого больше нет", 507: "На Яндекс Диске нет места", 403: "Яндекс не разрешил это действие",
                                 423: "Яндекс Диск сейчас не принимает изменения"}.get(e.code) or j.get("message") or f"Яндекс ответил {e.code}")
                err.code = e.code
                raise err from None
            except (OSError, ValueError) as e:
                if i == 3:
                    raise NetError("Нет связи с Яндекс Диском") from e
                time.sleep(1 + i)
        raise NetError("Нет связи с Яндекс Диском")

    def _wait(self, r: dict) -> None:
        h = r.get("href") or ""
        if "/operations" not in h:
            return
        for _ in range(600):
            s = self.call("GET", h, _abs=True).get("status")
            if s == "success":
                return
            if s == "failed":
                raise DiskError("Яндекс не закончил действие, попробуй ещё раз")
            time.sleep(1)

    def list(self, p: str) -> list[dict]:
        out, off = [], 0
        while True:
            e = self.call("GET", "/resources", path="disk:" + p, limit=1000, offset=off, preview_size="M",
                          fields="_embedded.total,_embedded.items.name,_embedded.items.type,_embedded.items.size,_embedded.items.modified,_embedded.items.preview").get("_embedded")
            if e is None:
                raise DiskError("Это не папка")
            for x in e.get("items") or []:
                try:
                    t = calendar.timegm(time.strptime(x["modified"][:19], "%Y-%m-%dT%H:%M:%S"))
                except (KeyError, ValueError):
                    t = 0
                out.append({"name": x["name"], "dir": x["type"] == "dir", "size": x.get("size") or 0, "mtime": t})
                if x.get("preview"):
                    if len(self.pics) > 20000:
                        self.pics.clear()
                    self.pics[join(p, x["name"])] = x["preview"]
            off += 1000
            if off >= (e.get("total") or 0):
                return out

    def space(self) -> dict:
        d = self.call("GET", "/")
        return {"used": d.get("used_space") or 0, "quota": d.get("total_space") or 0, "trash": d.get("trash_size") or 0}

    def trash(self) -> dict:
        out, off = [], 0
        while True:
            e = self.call("GET", "/trash/resources", path="trash:/", limit=1000, offset=off).get("_embedded") or {}
            for x in e.get("items") or []:
                try:
                    t = calendar.timegm(time.strptime((x.get("deleted") or "")[:19], "%Y-%m-%dT%H:%M:%S"))
                except ValueError:
                    t = 0
                out.append({"id": x["path"], "name": x["name"], "dir": x["type"] == "dir", "size": x.get("size") or 0, "mtime": t,
                            "from": (x.get("origin_path") or "").removeprefix("disk:"), "left": max(0, round(30 - (time.time() - t) / 86400)) if t else None})
            off += 1000
            if off >= (e.get("total") or 0):
                return {"items": sorted(out, key=lambda x: -x["mtime"]), "days": 30, "fixed": True}

    def trash_do(self, what: str, k: str) -> None:
        if what == "empty":
            self._wait(self.call("DELETE", "/trash/resources"))
        elif not str(k).startswith("trash:/") or k == "trash:/":
            raise DiskError("В корзине этого больше нет")
        elif what == "restore":
            self._wait(self.call("PUT", "/trash/resources/restore", path=k))
        else:
            self._wait(self.call("DELETE", "/trash/resources", path=k))

    def mkdir(self, p: str, new: bool = False) -> str:
        if new:
            p = join(parent(p), numbered(base(p), {x["name"] for x in self.list(parent(p))}, True))
        try:
            self.call("PUT", "/resources", path="disk:" + p)
        except DiskError as e:
            if new or getattr(e, "code", 0) != 409:          # 409 = it is already there
                raise
        return p

    def move(self, a: str, z: str) -> str:
        if a == z:
            return z
        if z.startswith(a + "/"):
            raise DiskError("Папку нельзя положить в саму себя")
        have = self.list(parent(z))
        src = next((x for x in self.list(parent(a)) if x["name"] == base(a)), None)
        taken = {x["name"] for x in have} - ({base(a)} if parent(a) == parent(z) else set())
        z = join(parent(z), numbered(base(z), taken, bool(src and src["dir"])))
        self._wait(self.call("POST", "/resources/move", **{"from": "disk:" + a, "path": "disk:" + z}))
        return z

    def delete(self, p: str) -> None:
        self._wait(self.call("DELETE", "/resources", path="disk:" + p))        # to Yandex's own trash

    def link(self, p: str) -> str:
        return self.call("GET", "/resources/download", path="disk:" + p)["href"]

    def up(self, p: str) -> str:
        return self.call("GET", "/resources/upload", path="disk:" + p, overwrite="false")["href"]

    def own(self, u: str) -> bool:
        return u.startswith("https://") and (urllib.parse.urlsplit(u).hostname or "").lower().endswith((".yandex.net", ".yandex.ru"))

    def open(self, p: str, off: int = 0, rng: str = ""):
        return self.open_url(self.link(p), f"bytes={off}-" if off else rng)

    def open_url(self, u: str, rng: str = "", timeout: float = 60):
        """The bytes of a file. The sign-in goes only to Yandex's own hosts, never along a redirect elsewhere."""
        for _ in range(6):
            try:
                return _http("GET", u, headers={**({"Authorization": "OAuth " + self._token()} if self.own(u) else {}), **({"Range": rng} if rng else {})},
                             timeout=timeout, follow=False)
            except urllib.error.HTTPError as e:
                if e.code not in (301, 302, 303, 307, 308):
                    raise (NetError if e.code >= 500 or e.code == 429 else DiskError)(f"Яндекс не отдал файл ({e.code})") from None
                u = urllib.parse.urljoin(u, e.headers.get("Location") or "")
        raise DiskError("Яндекс не отдал файл")

    def send(self, j: dict, p: str, size: int, read) -> str:
        """A file in pieces: Yandex remembers how much it has, a break costs one piece (also after VG was restarted: j["up"]).
        Each piece is answered when it is really there, so the bar shows the truth. read(offset, n) -> bytes."""
        up = j.get("up") or {}
        if up.get("p") != p or time.time() - up.get("at", 0) > 6 * 3600:
            up = j["up"] = {"p": p, "href": self.up(p), "at": time.time()}
            off = 0
        else:
            off = self._got(up["href"])
            if off is None:                                                  # the link has died
                up = j["up"] = {"p": p, "href": self.up(p), "at": time.time()}
                off = 0
        start, piece = j["base"], 1 << 19
        while True:
            j["done"] = start + off
            if off >= size and (size or off):
                break
            if j["stop"]:
                raise Stop
            b, t = read(off, min(piece, size - off)), time.time()
            if len(b) != min(piece, size - off):
                raise DiskError("Файл изменился во время копирования")
            h = {"Content-Length": str(len(b)), "Content-Type": "application/octet-stream"}
            if len(b) < size:
                h["Content-Range"] = f"bytes {off}-{off + len(b) - 1}/{size}"
            try:
                _http("PUT", up["href"], b, h, timeout=90).close()
            except urllib.error.HTTPError as e:
                if e.code == 412 or e.code >= 500 and e.code != 507:
                    raise NetError(f"Яндекс прервал приём ({e.code})") from None
                j.pop("up", None)
                raise DiskError({507: "На Яндекс Диске нет места", 413: "Файл больше, чем разрешает твой тариф Яндекса"}.get(e.code, f"Яндекс не принял файл ({e.code})")) from None
            off += len(b)
            piece = int(max(1 << 19, min(16 << 20, len(b) / max(0.2, time.time() - t) * 4)))
            if not size:
                break
        j.pop("up", None)
        for _ in range(120):                                                 # it is there only when the folder shows it
            try:
                if self.call("GET", "/resources", path="disk:" + p, fields="size").get("size", 0) == size:
                    return p
            except NetError:
                raise
            except DiskError:
                pass
            if j["stop"]:
                raise Stop
            time.sleep(1)
        raise DiskError("Яндекс принял файл, но пока не показывает его")

    def _got(self, u: str) -> int | None:
        try:
            with _http("HEAD", u, timeout=30) as r:
                return int(r.headers.get("Content-Length") or 0) if r.headers.get("X-Ya-Expect-Content-Length") else 0
        except urllib.error.HTTPError as e:
            if e.code >= 500:
                raise NetError("Яндекс не отвечает") from None
            return None


def _token_req(b: dict) -> dict:
    data = urllib.parse.urlencode({**b, "client_id": ya_id()}).encode()
    try:
        with _http("POST", YA_AUTH + "/token", data, {"Content-Type": "application/x-www-form-urlencoded"}) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            k = json.loads(e.read().decode("utf-8")).get("error")
        except ValueError:
            k = ""
        raise DiskError({"bad_verification_code": "Код не подошёл, возьми новый", "invalid_grant": "Код устарел, возьми новый",
                         "unauthorized_client": "Яндекс ещё проверяет приложение VG"}.get(k) or f"Яндекс не пустил ({k or e.code})") from None
    except (OSError, ValueError) as e:
        raise NetError("Нет связи с Яндексом") from e


def ya_id() -> str:
    return os.environ.get("VG_YANDEX_ID") or (read_json(DIR / "app.json", {}) or {}).get("yandex") or YA_ID


def _save_token(t: dict) -> None:
    if not t.get("access_token"):
        raise DiskError("Яндекс ответил непонятно")
    DIR.mkdir(parents=True, exist_ok=True)
    old = read_json(YA_F, {}) or {}
    write_json(YA_F, {"access_token": t["access_token"], "refresh_token": t.get("refresh_token") or old.get("refresh_token"),
                      "until": time.time() + float(t.get("expires_in") or 0) if t.get("expires_in") else 0})
    try:
        YA_F.chmod(0o600)
    except OSError:
        pass


# ------------------------------------------------------------------ the server's drive (server/hub/drive.py)
class Server:
    id, name = "server", "Сервер"

    def on(self) -> bool:
        from . import feedback
        return feedback.door() is not None

    def _req(self, method: str, path: str, data=None, headers: dict | None = None, timeout: float = 40):
        from . import feedback
        d = feedback.door()
        if not d:
            raise DiskError("Сначала подключись к серверу по коду")
        try:
            return _http(method, d[0] + path, data, {**(headers or {}), **d[1]}, timeout)
        except urllib.error.HTTPError as e:
            try:
                m = json.loads(e.read().decode("utf-8")).get("detail")
            except (ValueError, AttributeError):
                m = None
            err = (NetError if e.code in (409, 429, 500, 502, 503, 504) else DiskError)(m if isinstance(m, str) and m != "Not Found" else f"Сервер ответил {e.code}")
            err.code = e.code
            raise err from None
        except (OSError, http.client.HTTPException) as e:
            raise NetError("Нет связи с сервером") from e

    def j(self, method: str, path: str, body=None, timeout: float = 40) -> dict:
        with self._req(method, path, None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"),
                       {"Content-Type": "application/json"}, timeout) as r:
            try:
                return json.loads(r.read().decode("utf-8") or "{}")
            except (OSError, ValueError, http.client.HTTPException) as e:
                raise NetError("Нет связи с сервером") from e

    def _q(self, p: str) -> str:
        return urllib.parse.quote(p, safe="")

    def list(self, p: str) -> list[dict]:
        return self.j("GET", "/hub/drive?p=" + self._q(p))["items"]

    def space(self) -> dict:
        d = self.j("GET", "/hub/drive?p=%2F")
        return {"used": d["used"], "quota": d["quota"]}

    def mkdir(self, p: str, new: bool = False) -> str:
        return self.j("POST", "/hub/drive/mkdir", {"p": p, "new": new})["path"]

    def move(self, a: str, z: str) -> str:
        return self.j("POST", "/hub/drive/move", {"from": a, "to": z})["path"]

    def delete(self, p: str) -> None:
        self.j("POST", "/hub/drive/delete", {"p": p})

    def trash(self) -> dict:
        return self.j("GET", "/hub/drive/trash")

    def trash_do(self, what: str, k: str) -> None:
        self.j("POST", "/hub/drive/empty" if what == "empty" else f"/hub/drive/trash/{'restore' if what == 'restore' else 'remove'}", {"id": k}, 120)

    def open(self, p: str, off: int = 0, rng: str = ""):
        rng = f"bytes={off}-" if off else rng
        return self._req("GET", "/hub/drive/file?p=" + self._q(p), headers={"Range": rng} if rng else None, timeout=60)

    def send(self, j: dict, p: str, size: int, read) -> str:
        """In pieces of a few seconds; the server keeps what has come under j's key."""
        key, start, piece = f"{j['id']}-{j['i']}", j["base"], 1 << 20
        off = self.j("POST", "/hub/drive/up", {"p": p, "size": size, "key": key})["off"]
        while True:
            j["done"] = start + off
            if j["stop"]:
                try:
                    self.j("DELETE", "/hub/drive/up/" + key)
                except DiskError:
                    pass
                raise Stop
            b, t = read(off, min(piece, size - off)), time.time()
            if len(b) != min(piece, size - off):
                raise DiskError("Файл изменился во время копирования")
            with self._req("PUT", f"/hub/drive/up/{key}?off={off}", b, {"Content-Type": "application/octet-stream", "Content-Length": str(len(b))}, timeout=90) as r:
                try:
                    a = json.loads(r.read().decode("utf-8"))
                except (OSError, ValueError, http.client.HTTPException) as e:
                    raise NetError("Нет связи с сервером") from e
            off = a["off"]
            piece = int(max(1 << 19, min(32 << 20, len(b) / max(0.1, time.time() - t) * 4)))
            if a.get("path"):
                j["done"] = start + size
                return a["path"]


HIDE = {"System", "Library", "bin", "sbin", "usr", "private", "cores", "dev", "etc", "tmp", "var", "opt", "home"} if sys.platform == "darwin" else set()
WHOLE = (".app", ".photoslibrary", ".fcpbundle", ".imovielibrary", ".theater", ".key", ".pages", ".numbers", ".band", ".logicx", ".rtfd")     # a folder that is one document


class Local:
    """This computer's own files. Paths look the same everywhere: /Users/me/a.mp4, on Windows /C:/Users/me/a.mp4 («/» = the disks)."""
    id, name = "local", "Компьютер"

    def on(self) -> bool:
        return True

    @staticmethod
    def real(p: str) -> Path:
        if not IS_WIN:
            return Path(p)
        q = p.strip("/")
        if not re.match(r"^[A-Za-z]:(/|$)", q):
            raise DiskError("Это не папка")
        return Path(q + "/" if len(q) == 2 else q)

    @staticmethod
    def virt(p) -> str:
        s = str(p).replace("\\", "/") if IS_WIN else str(p)
        return "/" + s.strip("/")

    def _ask(self, fn):
        try:
            return fn()
        except FileNotFoundError:
            raise DiskError("Этого больше нет") from None
        except NotADirectoryError:
            raise DiskError("Это не папка") from None
        except PermissionError:
            raise DiskError("Система не пускает VG в эту папку" + ("" if IS_WIN else ". Разреши в Настройках → Конфиденциальность → Файлы и папки")) from None

    def list(self, p: str) -> list[dict]:
        if IS_WIN and p == "/":
            return [{"name": f"{c}:", "dir": True, "size": 0, "mtime": 0} for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:/")]
        out = []
        for x in self._ask(lambda: list(os.scandir(self.real(p)))):
            if x.name.startswith((".", "~$")) or p == "/" and x.name in HIDE or not IS_WIN and x.name == "Library" and Path(x.path).parent == HOME or x.name.lower() in ("desktop.ini", "thumbs.db", "$recycle.bin", "system volume information", "icon\r"):
                continue
            try:
                s, d = x.stat(), x.is_dir()
            except OSError:
                continue
            out.append({"name": x.name, "dir": d, "size": 0 if d else s.st_size, "mtime": s.st_mtime, **({"whole": True} if d and x.name.lower().endswith(WHOLE) else {})})
        return out

    def space(self) -> dict:
        u = shutil.disk_usage(HOME)
        return {"used": u.used, "quota": u.total}

    def mkdir(self, p: str, new: bool = False) -> str:
        q = self.real(p)
        if new:
            q = q.with_name(numbered(q.name, {x.name for x in self._ask(lambda: list(q.parent.iterdir()))}, True))
        self._ask(lambda: q.mkdir(parents=True, exist_ok=True))
        return self.virt(q)

    def move(self, a: str, z: str) -> str:
        if a == z:
            return z
        if z.startswith(a + "/"):
            raise DiskError("Папку нельзя положить в саму себя")
        x, y = self.real(a), self.real(z)
        if y.exists() and not (x.exists() and x.samefile(y)):
            y = y.with_name(numbered(y.name, {q.name for q in y.parent.iterdir()}, x.is_dir()))
        try:
            self._ask(lambda: x.rename(y))
        except OSError as e:
            raise DiskError("Не получилось перенести: " + (e.strerror or "")) from None
        return self.virt(y)

    def same(self, a: str, z: str) -> bool:
        """On one volume a move is instant; to another disk the file is copied, like in Finder."""
        return self._ask(lambda: self.real(a).stat().st_dev == self.real(z).stat().st_dev)

    def delete(self, p: str) -> None:
        q = self.real(p)
        if len(q.parts) < 3 or q == HOME or q in HOME.parents:
            raise DiskError("Эту папку удалять нельзя")
        self._ask(lambda: q.lstat())
        if IS_WIN:
            import ctypes
            from ctypes import wintypes

            class Op(ctypes.Structure):
                _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort),
                            ("fAny", wintypes.BOOL), ("hMap", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]
            buf = ctypes.create_unicode_buffer(str(q) + "\0\0", len(str(q)) + 2)
            op = Op(None, 3, ctypes.cast(buf, wintypes.LPCWSTR), None, 0x40 | 0x10 | 0x4 | 0x400, False, None, None)      # to the bin, no questions
            if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) or op.fAny:
                raise DiskError("Не получилось удалить: файл занят или нет прав")
            return
        try:
            from Foundation import NSURL, NSFileManager
            ok = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(NSURL.fileURLWithPath_(str(q)), None, None)
            ok = ok[0] if isinstance(ok, tuple) else ok
        except ImportError:
            ok = False
        if not ok:
            raise DiskError("Не получилось убрать в корзину")

    def open(self, p: str, off: int = 0, rng: str = ""):
        f = self._ask(lambda: open(self.real(p), "rb"))
        f.seek(off)
        return f

    def send(self, j: dict, p: str, size: int, read) -> str:
        """Into a hidden .vgpart next to the place; what is already there stays."""
        dst = self.real(p)
        tmp = dst.with_name(f".{dst.name[:180]}.vgpart")
        off = tmp.stat().st_size if tmp.exists() else 0
        if off > size:
            tmp.unlink()
            off = 0
        with open(tmp, "ab") as f:
            while off < size:
                j["done"] = j["base"] + off
                if j["stop"]:
                    break
                b = read(off, min(CHUNK, size - off))
                if not b:
                    raise NetError("передача оборвалась")
                f.write(b)
                off += len(b)
        if j["stop"]:
            tmp.unlink(missing_ok=True)
            raise Stop
        if dst.exists():
            dst = dst.with_name(numbered(dst.name, {x.name for x in dst.parent.iterdir()}, False))
        tmp.replace(dst)
        j["done"] = j["base"] + size
        return self.virt(dst)


D = {"yandex": Yandex(), "server": Server(), "local": Local()}


def disk(k: str):
    if k not in D:
        raise DiskError("Такого диска нет")
    return D[k]


def norm(p) -> str:
    parts = [x for x in str(p or "/").split("/") if x]
    if any(x in (".", "..") for x in parts):
        raise DiskError("Неверный путь")
    return "/" + "/".join(parts)


SAFE = re.compile(r'[<>:"|?*\\\x00-\x1f]')


def fit_name(name: str, to: str) -> str:
    """Yandex allows names Windows (the server) can't keep: «Интервью: дубль 1?» -> «Интервью_ дубль 1_»."""
    if to in ("yandex", "google"):
        return name
    n = SAFE.sub("_", name).rstrip(". ")[:200] or "_"
    return "_" + n if re.match(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", n, re.I) or n.lower() == ".trash" else n


# ------------------------------------------------------------------ copying between places
class _Src:
    """read(offset, n) of a file anywhere: one open connection, a new one from the right byte after a break."""
    def __init__(self, d, p: str):
        self.d, self.p, self.f, self.at = d, p, None, 0

    def read(self, off: int, n: int) -> bytes:
        if self.f is None or off != self.at:
            self.close()
            self.f = self.d.open(self.p, off)
            if off and self.d.id != "local" and getattr(self.f, "status", 206) != 206:
                self.close()
                raise DiskError("Источник не умеет продолжать с середины")
            self.at = off
        out = b""
        try:
            while len(out) < n and (b := self.f.read(n - len(out))):
                out += b
        except (OSError, http.client.HTTPException) as e:
            self.close()
            raise NetError("передача оборвалась") from e
        self.at += len(out)
        if len(out) < n:
            self.close()
            raise DiskError("Файл изменился во время копирования") if self.d.id == "local" else NetError("передача оборвалась")
        return out

    def close(self) -> None:
        f, self.f = self.f, None
        if f:
            f.close()


def _direct(j: dict, src, sp: str, dst, dp: str, size: int) -> bool | None:
    """Yandex <-> the server without this computer. None = the server could not take the link: go through here."""
    if {src.id, dst.id} != {"yandex", "server"} or j.get("around") == j["i"]:
        return None
    s, start, key = D["server"], j["base"], f"{j['id']}-{j['i']}"
    if dst.id == "server":
        jid = s.j("POST", "/hub/drive/pull", {"url": src.link(sp), "p": dp, "size": size, "key": key})["job"]
    else:
        up = j.get("up") or {}                                               # the same link as before the break: Yandex goes on from its byte
        if up.get("p") != dp or time.time() - up.get("at", 0) > 6 * 3600:
            up = j["up"] = {"p": dp, "href": dst.up(dp), "at": time.time()}
        jid = s.j("POST", "/hub/drive/push", {"p": sp, "url": up["href"], "key": key})["job"]
    while True:
        if j["stop"]:
            s.j("DELETE", f"/hub/drive/job/{jid}" + (f"?p={s._q(dp)}" if dst.id == "server" else ""))
            raise Stop
        r = s.j("GET", f"/hub/drive/job/{jid}")
        j["wait"] = ""
        j["done"] = start + r["done"]
        if r["state"] == "done":
            j.pop("up", None)
            return True
        if r["state"] != "run":
            if r["error"] in ("облако ответило 401", "облако ответило 403"):
                j["done"], j["around"] = start, j["i"]
                return None
            if not r.get("soft"):
                j.pop("up", None)
            raise (NetError if r.get("soft") else DiskError)(r["error"] or "передача остановлена")
        time.sleep(0.5)


def _one(j: dict, src, sp: str, dst, dp: str, size: int) -> None:
    """One file. The connection may break as often as it likes: wait and go on from the same place."""
    j["file"], j["base"], miss, last = base(sp), j["ready"], 0, -1
    while True:
        s = None
        try:
            if _direct(j, src, sp, dst, dp, size) is None:
                j["direct"] = False
                s = _Src(src, sp)
                dst.send(j, dp, size, lambda o, n: _live(j, s.read(o, n)))
            j["done"], j["wait"] = j["base"] + size, ""
            return
        except (NetError, OSError, http.client.HTTPException) as e:
            if isinstance(e, OSError) and e.errno in (28, 13, 30):           # no space, no rights, read-only
                raise DiskError({28: "На диске нет места"}.get(e.errno, "Система не даёт записать в эту папку")) from e
            miss = 0 if j["done"] > last else miss + 1
            last = j["done"]
            j["wait"] = "Нет связи, продолжу сам"
            log("[disks] waits:", type(e).__name__, e)
            _save_jobs()
            for _ in range(min(40, 2 + miss * 4) * 2):
                if j["stop"]:
                    break
                time.sleep(0.5)
        finally:
            if s:
                s.close()


def _live(j: dict, b: bytes) -> bytes:
    j["wait"] = ""
    return b


def _walk(j: dict, src, p: str, is_dir: bool, size: int, dst, dp: str, files: list, dirs: list) -> None:
    if j["stop"]:
        raise Stop
    if not is_dir:
        if src.id == "google":                                               # Google's own documents get their size only now
            size = _patient(j, lambda: src.measure(p, size))
        files.append([p, dp, size])
        return
    dirs.append(dp)
    taken: set[str] = set()
    for x in src.list(p):
        if src.id == "local" and src.real(join(p, x["name"])).is_symlink():
            continue
        if x.get("web") or x.get("short") and x["dir"]:                      # Google: has no file form; a shortcut may lead back up
            continue
        n = numbered(fit_name(x["name"], dst.id), taken, x["dir"])       # two names that became one after fitting
        taken.add(n)
        _walk(j, src, join(p, x["name"]), x["dir"], x["size"], dst, join(dp, n), files, dirs)


def _patient(j: dict, fn):
    """The small steps around the files also wait for the internet."""
    n = 0
    while True:
        try:
            r = fn()
            j["wait"] = ""
            return r
        except NetError:
            j["wait"], n = "Нет связи, продолжу сам", n + 1
            for _ in range(min(30, 3 * n) * 2):
                if j["stop"]:
                    raise Stop from None
                time.sleep(0.5)


def _run(j: dict) -> None:
    src, dst, dp = D[j["from"]], D[j["to"]], j["dir"]
    try:
        with _slots:
            if not j.get("files"):
                def plan():
                    taken, files, dirs = {x["name"] for x in dst.list(dp)}, [], []
                    for x in j["items"]:
                        n = numbered(fit_name(base(x["p"]), dst.id), taken, x["dir"])
                        taken.add(n)
                        _walk(j, src, x["p"], x["dir"], x["size"], dst, join(dp, n), files, dirs)
                    return files, dirs
                files, dirs = _patient(j, plan)
                j.update(total=sum(f[2] for f in files), n=len(files))
                sp = _patient(j, dst.space) if dst.id != "local" else {"quota": shutil.disk_usage(Local.real(dp)).free, "used": 0}
                if j["total"] > sp["quota"] - sp["used"]:
                    raise DiskError(f"Не хватает места: нужно {human(j['total'])}, свободно {human(sp['quota'] - sp['used'])}")
                for d in dirs:
                    _patient(j, lambda d=d: dst.mkdir(d))
                j["files"] = files
                _save_jobs()
            elif j["i"]:                                                     # after a restart: the last file may have arrived without us
                a, b, size = j["files"][j["i"] - 1]
                if j["ready"] < sum(f[2] for f in j["files"][:j["i"]]) or not size:
                    if any(x["name"] == base(b) and x["size"] == size for x in _patient(j, lambda: dst.list(parent(b)))):
                        j["ready"] = sum(f[2] for f in j["files"][:j["i"]])
                    else:
                        j["i"] -= 1
            for i in range(j["i"], len(j["files"])):
                if j["stop"]:
                    raise Stop
                a, b, size = j["files"][i]
                j["i"] = i + 1
                _save_jobs()
                _one(j, src, a, dst, b, size)
                j["ready"] += size
        if j.get("cut"):                                                     # a move to another disk of this computer
            for x in j["items"]:
                src.delete(x["p"])
        j["state"] = "done"
    except Stop:
        j["state"] = "stopped"
    except Exception as e:  # noqa: BLE001
        j.update(state="error", error=str(e) if isinstance(e, DiskError) else "Не получилось скопировать")
        log("[disks] copy", src.id, "->", dst.id, type(e).__name__, e)
    finally:
        j["end"], j["wait"] = time.time(), ""
        _save_jobs()


JOBS_F = DIR / "jobs.json"
_jlock = threading.Lock()


def _save_jobs() -> None:
    """What is not finished, for the next start (0600: it may hold a temporary upload link)."""
    with _jlock:
        left = [{k: v for k, v in j.items() if k not in ("stop", "wait")} for j in list(JOBS.values()) if j["state"] in ("run", "error")]
        if not left and not JOBS_F.exists():
            return
        DIR.mkdir(parents=True, exist_ok=True)
        write_json(JOBS_F, left)
        try:
            JOBS_F.chmod(0o600)
        except OSError:
            pass


def start() -> None:
    """VG opened: everything that was on its way goes on."""
    for j in read_json(JOBS_F, []) or []:
        try:
            if j["id"] in JOBS or j["from"] not in D or j["to"] not in D or time.time() - j["at"] > 7 * 86400:
                continue
            JOBS[j["id"]] = j
            j.update(stop=False, wait="", done=j["ready"])
            if j["state"] == "run":
                threading.Thread(target=_run, args=(j,), daemon=True, name="disks-copy").start()
        except (KeyError, TypeError):
            pass


def copy(src, items: list[dict], dst, dp: str, cut: bool = False) -> dict:
    for k in [k for k, v in JOBS.items() if v["state"] != "run" and time.time() - v["end"] > (30 if v["state"] != "error" else 86400)]:
        JOBS.pop(k, None)
    names = [base(x["p"]) for x in items]
    j = {"id": secrets.token_hex(6), "from": src.id, "to": dst.id, "dir": dp, "title": names[0] + (f" и ещё {len(names) - 1}" if len(names) > 1 else ""),
         "items": items, "file": "", "i": 0, "n": 0, "done": 0, "ready": 0, "base": 0, "total": 0, "state": "run", "error": "", "wait": "", "cut": cut,
         "direct": {src.id, dst.id} == {"yandex", "server"}, "stop": False, "at": time.time(), "end": 0}
    JOBS[j["id"]] = j
    _save_jobs()
    threading.Thread(target=_run, args=(j,), daemon=True, name="disks-copy").start()
    return j


def busy() -> bool:
    return any(j["state"] == "run" and not j["wait"] for j in list(JOBS.values()))      # one that waits for the internet goes on after a restart


def _items(k: str, paths) -> list[dict]:
    """[{p, dir, size}] of what was picked, read again from the disk itself."""
    out, dirs = [], {}
    for p in [norm(x) for x in paths or []][:500]:
        d = parent(p)
        if d not in dirs:
            dirs[d] = {x["name"]: x for x in disk(k).list(d)}
        x = dirs[d].get(base(p))
        if p == "/" or not x:
            raise DiskError("Файла больше нет, обнови папку")
        out.append({"p": p, "dir": x["dir"], "size": x["size"]})
    if not out:
        raise DiskError("Ничего не выбрано")
    return out


def not_yet(s, d) -> None:
    """Google <-> another cloud (Dima, 2026-12-27: later)."""
    if s is not d and "google" in (s.id, d.id) and "local" not in (s.id, d.id):
        raise DiskError("Пока такая команда недоступна: между Google и другим диском файлы не копируются. Сначала скачай на компьютер")


def _google_key():
    from . import gdrive
    return gdrive.client()


# ------------------------------------------------------------------ routes
@bp.before_request
def _mine():
    """This computer's files are here: only VG's own page may ask (no other site, no other name for 127.0.0.1)."""
    if request.host.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost") or request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
        return jsonify(ok=False, error="нельзя"), 403
    return None


def _go(fn):
    try:
        return jsonify({**(fn() or {}), "ok": True})
    except DiskError as e:
        return jsonify(ok=False, error=str(e))


@bp.get("/api/disks")
def api_state():
    return jsonify(ok=True, home=Local.virt(HOME), win=IS_WIN, disks=[{"id": "server", "name": "Сервер", "on": D["server"].on(), "can": True},
                                   {"id": "yandex", "name": "Яндекс", "on": D["yandex"].on(), "can": bool(ya_id())},
                                   {"id": "google", "name": "Google", "on": D["google"].on(), "can": bool(_google_key())},
                                   {"id": "local", "name": "Компьютер", "on": True, "can": True}])


@bp.post("/api/disks/list")
def api_list():
    b = request.get_json(silent=True) or {}

    def f():
        p = norm(b.get("p"))
        d = disk(b.get("d"))
        items = d.list(p)
        if d.id == "google" and d.keep(p):
            return {"p": p, "items": items, "keep": True}
        items.sort(key=lambda x: (not x["dir"], [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x["name"].lower())]))
        return {"p": p, "items": items}
    return _go(f)


@bp.post("/api/disks/space")
def api_space():
    return _go(lambda: disk((request.get_json(silent=True) or {}).get("d")).space())


@bp.post("/api/disks/mkdir")
def api_mkdir():
    b = request.get_json(silent=True) or {}

    def f():
        n = str(b.get("name") or "").strip().replace("/", "_")
        if not n:
            raise DiskError("Назови папку")
        return {"path": disk(b.get("d")).mkdir(join(norm(b.get("p")), fit_name(n, b["d"])), True)}
    return _go(f)


@bp.post("/api/disks/rename")
def api_rename():
    b = request.get_json(silent=True) or {}

    def f():
        p, n = norm(b.get("p")), str(b.get("name") or "").strip().replace("/", "_")
        if not n or p == "/":
            raise DiskError("Назови файл")
        return {"path": disk(b.get("d")).move(p, join(parent(p), fit_name(n, b["d"])))}
    return _go(f)


@bp.post("/api/disks/delete")
def api_delete():
    b = request.get_json(silent=True) or {}

    def f():
        d = disk(b.get("d"))
        for x in _items(b["d"], b.get("paths")):
            d.delete(x["p"])
    return _go(f)


@bp.post("/api/disks/trash")
def api_trash():
    b = request.get_json(silent=True) or {}

    def f():
        k = b.get("d")
        if k == "local":
            open_path("shell:RecycleBinFolder" if IS_WIN else str(HOME / ".Trash"))
            return {"opened": True}
        d = disk(k)
        if b.get("what") == "days" and k == "server":
            d.j("POST", "/hub/drive/trash/days", {"days": int(b.get("days") or 30)})
        elif b.get("what") in ("restore", "remove", "empty"):
            ids = [""] if b["what"] == "empty" else [str(x) for x in b.get("ids") or []][:500]
            for i in ids:
                d.trash_do(b["what"], i)
        return d.trash()
    return _go(f)


@bp.post("/api/disks/transfer")
def api_transfer():
    """Dropped somewhere: the same disk = move, another disk = copy (the original stays)."""
    b = request.get_json(silent=True) or {}

    def f():
        s, d, dp = disk(b.get("from")), disk(b.get("to")), norm(b.get("p"))
        not_yet(s, d)
        items = _items(b["from"], b.get("paths"))
        if s is d and s.id == "local" and not s.same(items[0]["p"], dp):
            return {"job": copy(s, items, d, dp)["id"]}
        if s is d:
            for x in items:
                if parent(x["p"]) != dp:
                    d.move(x["p"], join(dp, base(x["p"])))
            return {"moved": len(items)}
        return {"job": copy(s, items, d, dp)["id"]}
    return _go(f)


@bp.post("/api/disks/upload")
def api_upload():
    b = request.get_json(silent=True) or {}

    def f():
        ps = [Path(os.path.expanduser(str(x))) for x in b.get("paths") or []]
        items = [{"p": Local.virt(p), "dir": p.is_dir(), "size": 0 if p.is_dir() else p.stat().st_size} for p in ps if p.exists()]
        if not items:
            raise DiskError("Файл не найден")
        return {"job": copy(D["local"], items, disk(b.get("d")), norm(b.get("p")))["id"]}
    return _go(f)


@bp.post("/api/disks/download")
def api_download():
    b = request.get_json(silent=True) or {}

    def f():
        dst = Path(os.path.expanduser(str(b.get("dir") or HOME / "Downloads")))
        if not dst.is_dir():
            raise DiskError("Папки нет")
        return {"job": copy(disk(b.get("d")), _items(b["d"], b.get("paths")), D["local"], Local.virt(dst))["id"]}
    return _go(f)


@bp.get("/api/disks/jobs")
def api_jobs():
    return jsonify(ok=True, jobs=[{k: v for k, v in j.items() if k not in ("stop", "up", "files", "items", "base")} for j in sorted(JOBS.values(), key=lambda j: j["at"])])


@bp.post("/api/disks/jobs/<jid>/<what>")
def api_job(jid, what):
    j = JOBS.get(jid)
    if j and what == "stop":
        j["stop"] = True
    elif j and what == "hide" and j["state"] != "run":
        JOBS.pop(jid, None)
        _save_jobs()
    elif j and what == "again" and j["state"] == "error":
        j.update(state="run", error="", end=0, done=j["ready"])
        threading.Thread(target=_run, args=(j,), daemon=True, name="disks-copy").start()
    elif j and what == "show" and j["to"] == "local":
        open_path(str(Local.real(j["dir"])))
    return jsonify(ok=bool(j))


@bp.post("/api/disks/yandex/login")
def api_login():
    def f():
        if not ya_id():
            raise DiskError("Вход в Яндекс появится в следующем обновлении")
        v = secrets.token_urlsafe(64)[:96]
        _pkce["v"] = v
        ch = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")
        open_path(f"{YA_AUTH}/authorize?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": ya_id(), "redirect_uri": YA_BACK, "scope": YA_SCOPE, "code_challenge": ch,
            "code_challenge_method": "S256", "force_confirm": "yes"}))
    return _go(f)


@bp.post("/api/disks/yandex/code")
def api_code():
    c = re.sub(r"\s+", "", str((request.get_json(silent=True) or {}).get("code") or ""))

    def f():
        if not re.fullmatch(r"[\w-]{4,64}", c):
            raise DiskError("Вставь код со страницы Яндекса")
        if not _pkce.get("v"):
            raise DiskError("Нажми «Войти» ещё раз")
        _save_token(_token_req({"grant_type": "authorization_code", "code": c, "code_verifier": _pkce["v"]}))
        _pkce.clear()
        D["yandex"].space()
    return _go(f)


@bp.post("/api/disks/yandex/logout")
def api_logout():
    YA_F.unlink(missing_ok=True)
    return jsonify(ok=True)
