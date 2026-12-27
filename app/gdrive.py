"""Google Drive among the disks (Dima, 2026-12-27): own files, «Доступные мне» (what clients opened for this mail), links, trash.

Google keeps files by id, names may repeat and hold «/». The rest of VG works with paths, so here a path is
/<section>/<name>/<name>…; every name inside a folder is made unique and stays with its file while VG runs (_names).
Google's own documents have no size and no bytes: they are exported (docx, xlsx, pptx) when somebody needs them.

Sign-in: Google's page in the browser, the answer comes to 127.0.0.1 (OAuth for desktop apps, PKCE). The key of the app is
DIR/app.json {"google": {id, secret}}; a fresh client_secret_*.json in Downloads is taken from there by itself. The person's
sign-in stays on this computer (SUP/disks/google.json, 0600)."""
from __future__ import annotations

import base64
import calendar
import hashlib
import html
import http.client
import http.server
import io
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import jsonify, request

from . import disks as X
from .common import HOME, SUP, log, open_path, read_json, write_json
from .disks import DIR, DiskError, NetError, Stop, _go, base, bp, join, norm, numbered, parent

TOK_F, APP_F, LINKS_F = DIR / "google.json", DIR / "app.json", DIR / "google_links.json"
API, UPL = "https://www.googleapis.com/drive/v3", "https://www.googleapis.com/upload/drive/v3/files"
AUTH, TOKEN = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/drive"
G = "application/vnd.google-apps."
FOLDER, SHORT = G + "folder", G + "shortcut"
MY, SHARED, TEAM, LINK, RECENT, STAR, ROOM = "Мой диск", "Доступные мне", "Общие диски", "По ссылке", "Недавние", "Помеченные", "Хранилище"
SECTIONS = (MY, SHARED, TEAM, LINK, RECENT, STAR, ROOM)
FIELDS = ("id,name,mimeType,size,modifiedTime,sharedWithMeTime,trashedTime,explicitlyTrashed,parents,thumbnailLink,webViewLink,resourceKey,"
          "sharingUser(displayName,emailAddress),shortcutDetails,capabilities(canTrash,canRename,canMoveItemWithinDrive,canDownload)")
O = "application/vnd.openxmlformats-officedocument."
EXPORT = {"document": (".docx", O + "wordprocessingml.document"), "spreadsheet": (".xlsx", O + "spreadsheetml.sheet"),
          "presentation": (".pptx", O + "presentationml.presentation"), "drawing": (".png", "image/png")}
BUSY = {"rateLimitExceeded", "userRateLimitExceeded", "backendError", "internalError"}
WHY = {"storageQuotaExceeded": "На Google Диске нет места", "accessNotConfigured": "В проекте Google не включён Google Drive API",
       "insufficientFilePermissions": "Владелец не разрешил это действие", "forbidden": "Владелец не разрешил это действие",
       "cannotDownloadFile": "Владелец запретил скачивать этот файл", "cannotDownloadAbusiveFile": "Google считает этот файл опасным и не отдаёт его",
       "downloadQuotaExceeded": "Этот файл сегодня скачивали слишком часто, Google отдаст его завтра", "exportSizeLimitExceeded": "Документ больше 10 МБ: открой его в браузере",
       "insufficientPermissions": "Войди в Google заново и оставь галочку доступа к Диску", "ACCESS_TOKEN_SCOPE_INSUFFICIENT": "Войди в Google заново и оставь галочку доступа к Диску"}
NOT_HERE = "Сюда положить нельзя: выбери папку в «Моём диске»"


def stamp(s: str | None) -> float:
    try:
        return calendar.timegm(time.strptime((s or "")[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0


def _private(f, data) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    write_json(f, data)
    try:
        f.chmod(0o600)
    except OSError:
        pass


def client() -> dict | None:
    """The app's key {id, secret}. A key file just downloaded from Google's console is picked up from Downloads."""
    a = read_json(APP_F, {}) or {}
    if (a.get("google") or {}).get("id"):
        return a["google"]
    try:
        new = sorted((HOME / "Downloads").glob("client_secret*.json"), key=lambda f: -f.stat().st_mtime)
    except OSError:
        new = []
    for f in new[:5]:
        k = read_json(f, {}) or {}
        k = k.get("installed") if isinstance(k, dict) else None
        if isinstance(k, dict) and str(k.get("client_id", "")).endswith(".apps.googleusercontent.com"):
            _private(APP_F, {**a, "google": {"id": k["client_id"], "secret": k.get("client_secret") or ""}})
            return read_json(APP_F, {})["google"]
    return None


class _Bytes(io.BytesIO):
    """An exported document, answering like a web response."""
    def __init__(self, b: bytes, rng: str = ""):
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", rng or "")
        a, z = (int(m[1]), int(m[2]) if m[2] else len(b) - 1) if m else (0, len(b) - 1)
        part = b[a:z + 1]
        super().__init__(part)
        self.status = 206 if m else 200
        self.headers = {"Content-Length": str(len(part)), **({"Content-Range": f"bytes {a}-{a + len(part) - 1}/{len(b)}"} if m else {})}


class Google:
    id, name = "google", "Google Диск"

    def __init__(self):
        self._lock, self._tl = threading.RLock(), threading.Lock()
        self.reset()

    def reset(self) -> None:
        self._dirs: dict[str, tuple] = {}          # path -> (when, {shown name: item})
        self._names: dict[str, dict] = {}          # folder -> {file id: (real name, shown name)}
        self._made: dict[str, tuple] = {}          # just created: Google's list may not show it for some seconds
        self._docs: dict[tuple, bytes] = {}

    # ---------------------------------------------------------------- the sign-in
    def _t(self) -> dict:
        return read_json(TOK_F, {}) or {}

    def on(self) -> bool:
        return bool(self._t().get("refresh_token"))

    def _token(self, bad: str = "") -> str:
        with self._tl:
            t = self._t()
            if not t.get("refresh_token"):
                raise DiskError("Google Диск не подключён")
            if t.get("access_token") and t["access_token"] != bad and time.time() < t.get("until", 0) - 90:
                return t["access_token"]
            try:
                n = token_req({"grant_type": "refresh_token", "refresh_token": t["refresh_token"]})
            except DiskError as e:
                if getattr(e, "kind", "") == "invalid_grant":
                    TOK_F.unlink(missing_ok=True)
                    self.reset()
                    raise DiskError("Google просит войти заново") from None
                raise
            save_token(n)
            return n["access_token"]

    # ---------------------------------------------------------------- requests
    def req(self, method: str, url: str, body=None, headers: dict | None = None, timeout: float = 40):
        """An answered request, with the sign-in; it goes to Google's own hosts only."""
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not url.startswith("https://") or not host.endswith((".googleapis.com", ".googleusercontent.com")):
            raise DiskError("Google ответил непонятно")
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if isinstance(body, dict) else body
        h = {**({"Content-Type": "application/json; charset=UTF-8"} if isinstance(body, dict) else {}), **(headers or {})}
        bad = ""
        for i in range(4):
            tok = self._token(bad)
            try:
                return X._http(method, url, data, {**h, "Authorization": "Bearer " + tok}, timeout)
            except urllib.error.HTTPError as e:
                if e.code == 401 and not bad:
                    bad = tok
                    continue
                err = self._why(e)
                if isinstance(err, NetError) and i < 3:
                    time.sleep(1 + i * 2)
                    continue
                raise err from None
            except (OSError, http.client.HTTPException) as e:
                if i == 3:
                    raise NetError("Нет связи с Google Диском") from e
                time.sleep(1 + i)
        raise NetError("Нет связи с Google Диском")

    @staticmethod
    def _why(e: urllib.error.HTTPError) -> DiskError:
        try:
            j = json.loads(e.read().decode("utf-8")).get("error") or {}
            why = next((x.get("reason") for x in [*(j.get("errors") or []), *(j.get("details") or [])] if x.get("reason") in WHY or x.get("reason") in BUSY), "")
        except (ValueError, AttributeError, OSError):
            why = ""
        soft = e.code in (408, 429) or e.code >= 500 or why in BUSY
        err = (NetError if soft else DiskError)(WHY.get(why) or {401: "Google просит войти заново", 403: "Владелец не разрешил это действие",
                                                404: "На Google Диске этого больше нет"}.get(e.code) or f"Google ответил {e.code}")
        err.code = e.code
        return err

    def call(self, method: str, path: str, body: dict | None = None, headers: dict | None = None, **q) -> dict:
        with self.req(method, API + path + ("?" + urllib.parse.urlencode(q) if q else ""), body, headers) as r:
            try:
                return json.loads(r.read().decode("utf-8") or "{}")
            except (OSError, ValueError, http.client.HTTPException) as e:
                raise NetError("Нет связи с Google Диском") from e

    def _all(self, most: int = 10000, **q) -> list[dict]:
        out, page = [], ""
        while True:
            r = self.call("GET", "/files", **{"pageSize": min(1000, most), "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", "spaces": "drive",
                                              "fields": f"nextPageToken,files({FIELDS})", **q, **({"pageToken": page} if page else {})})
            out += r.get("files") or []
            page = r.get("nextPageToken")
            if not page or len(out) >= most:
                return out[:most]

    @staticmethod
    def _key(x: dict) -> dict:
        """Old files opened by a link want its key back."""
        return {"X-Goog-Drive-Resource-Keys": f"{x['id']}/{x['key']}"} if x.get("key") else {}

    # ---------------------------------------------------------------- items and paths
    @staticmethod
    def _item(f: dict, when: str = "modifiedTime") -> dict:
        s = f.get("shortcutDetails") or {}
        mime, short = (s.get("targetMimeType") or "", True) if f["mimeType"] == SHORT else (f["mimeType"], False)
        kind = mime.removeprefix(G) if mime.startswith(G) else ""
        c, u = f.get("capabilities") or {}, f.get("sharingUser") or {}
        x = {"real": f["name"], "dir": mime == FOLDER, "size": int(f.get("size") or 0), "mtime": stamp(f.get(when) or f.get("modifiedTime")),
             "id": s.get("targetId") if short else f["id"], "own": f["id"], "key": s.get("targetResourceKey") if short else f.get("resourceKey"),
             "mime": mime, "short": short, "ext": EXPORT[kind][0] if kind in EXPORT else "", "doc": bool(kind) and mime != FOLDER,
             "web": bool(kind) and mime != FOLDER and kind not in EXPORT, "pic": f.get("thumbnailLink") or "", "url": f.get("webViewLink") or "",
             "parents": f.get("parents") or [], "who": u.get("displayName") or u.get("emailAddress") or "", "can": c}
        return x

    def _shown(self, where: str, items: list[dict]) -> dict[str, dict]:
        """Unique names; the one a file has got stays its own, also when a namesake goes away."""
        with self._lock:
            had, new = self._names.get(where, {}), {}
            taken = set()
            for x in items:
                h = had.get(x["own"])
                if h and h[0] == x["real"]:
                    new[x["own"]] = h
                    taken.add(h[1])
            for x in items:
                if x["own"] not in new:
                    n = re.sub(r"[/\x00-\x1f]", "_", x["real"]).strip() or "_"
                    n = "_" + n if n in (".", "..") else n
                    n = n if not x["ext"] or n.lower().endswith(x["ext"]) else n + x["ext"]
                    n = numbered(n, taken, x["dir"])
                    taken.add(n)
                    new[x["own"]] = (x["real"], n)
            self._names[where] = new
            return {new[x["own"]][1]: x for x in items}

    def _read(self, p: str) -> dict[str, dict]:
        if not self.on():
            raise DiskError("Google Диск не подключён")
        if p == "/":
            return {n: {"dir": True, "size": 0, "mtime": 0, "id": "root" if n == MY else "", "own": n, "real": n, "ext": "", "sec": True} for n in SECTIONS}
        if parent(p) == "/":
            n = base(p)
            if n == SHARED:
                fs = [self._item(f, "sharedWithMeTime") for f in self._all(5000, q="sharedWithMe=true and trashed=false", orderBy="sharedWithMeTime desc")]
            elif n == RECENT:
                fs = [self._item(f) for f in self._all(100, q=f"trashed=false and mimeType!='{FOLDER}'", orderBy="recency desc")]
            elif n == STAR:
                fs = [self._item(f) for f in self._all(2000, q="starred=true and trashed=false", orderBy="folder,name_natural")]
            elif n == ROOM:
                fs = [self._item(f) for f in self._all(200, q=f"'me' in owners and trashed=false and mimeType!='{FOLDER}'", orderBy="quotaBytesUsed desc")]
            elif n == TEAM:
                ds = self.call("GET", "/drives", pageSize=100, fields="drives(id,name)").get("drives") or []
                fs = [{**self._item({"id": d["id"], "name": d["name"], "mimeType": FOLDER}), "team": True} for d in ds]
            elif n == LINK:
                fs = []
                for k in read_json(LINKS_F, []) or []:
                    try:
                        fs.append(self._get(k["id"], k.get("key")))
                    except NetError:
                        raise
                    except DiskError:                                        # closed by its owner
                        pass
            elif n == MY:
                fs = [self._item(f) for f in self._all(q="'root' in parents and trashed=false")]
            else:
                raise DiskError("На Google Диске этого больше нет")
            return self._shown(p, fs)
        d = self.node(p)
        if not d["dir"]:
            raise DiskError("Это не папка")
        return self._shown(p, [self._item(f) for f in self._folder(d)])

    def _folder(self, d: dict) -> list[dict]:
        if not re.fullmatch(r"[\w-]+", d["id"]):
            raise DiskError("Google ответил непонятно")
        out, page = [], ""
        while True:
            r = self.call("GET", "/files", None, self._key(d), q=f"'{d['id']}' in parents and trashed=false", pageSize=1000, supportsAllDrives="true",
                          includeItemsFromAllDrives="true", fields=f"nextPageToken,files({FIELDS})", **({"pageToken": page} if page else {}))
            out += r.get("files") or []
            page = r.get("nextPageToken")
            if not page:
                return out

    def _get(self, i: str, key: str | None = None) -> dict:
        x = self._item(self.call("GET", "/files/" + urllib.parse.quote(i, safe=""), None, self._key({"id": i, "key": key}), supportsAllDrives="true", fields=FIELDS))
        return {**x, "key": x.get("key") or key}

    def _look(self, p: str, age: float) -> dict[str, dict]:
        c = self._dirs.get(p)
        if c and time.time() - c[0] < age:
            return c[1]
        got = self._read(p)
        for q, (t, x) in list(self._made.items()):
            if time.time() - t > 60:
                self._made.pop(q, None)
            elif parent(q) == p and not any(y["own"] == x["own"] for y in got.values()) and base(q) not in got:
                got[base(q)] = x
        with self._lock:
            if len(self._dirs) > 400:
                self._dirs.clear()
            self._dirs[p] = (time.time(), got)
        return got

    def node(self, p: str) -> dict:
        """The file behind a path."""
        if p == "/":
            raise DiskError("Это не файл")
        m = self._made.get(p)
        if m and time.time() - m[0] < 60:
            return m[1]
        x = self._look(parent(p), 600).get(base(p)) or self._look(parent(p), 0).get(base(p))
        if not x:
            raise DiskError("На Google Диске этого больше нет")
        return x

    def _spot(self, p: str) -> dict:
        """A folder that can take new files."""
        if p == "/" or parent(p) == "/" and base(p) != MY:
            raise DiskError(NOT_HERE)
        x = self.node(p)
        if not x["dir"]:
            raise DiskError("Это не папка")
        return x

    def _forget(self, *ps: str) -> None:
        with self._lock:
            for p in ps:
                for d in (self._dirs, self._made):
                    for k in [k for k in d if k == p or k.startswith(p + "/")]:
                        d.pop(k, None)

    @staticmethod
    def keep(p: str) -> bool:
        """The order of these lists is Google's: the newest or the largest first."""
        return parent(p) == "/" and base(p) in (SHARED, RECENT, ROOM) or p == "/"

    # ---------------------------------------------------------------- what every disk can do
    def list(self, p: str) -> list[dict]:
        return [{"name": n, "dir": x["dir"], "size": x["size"], "mtime": x["mtime"], **{k: x[k] for k in ("doc", "web", "short", "who", "sec") if x.get(k)}}
                for n, x in self._look(p, 0).items()]

    def space(self) -> dict:
        a = self.call("GET", "/about", fields="user(emailAddress),storageQuota")
        q = a.get("storageQuota") or {}
        used = int(q.get("usage") or 0)
        return {"used": used, "quota": int(q["limit"]) if q.get("limit") else used + 10 ** 15, "trash": int(q.get("usageInDriveTrash") or 0),
                "mail": (a.get("user") or {}).get("emailAddress") or "", **({} if q.get("limit") else {"endless": True})}

    def mkdir(self, p: str, new: bool = False) -> str:
        d = self._spot(parent(p))
        have = self._look(parent(p), 0)
        if new:
            p = join(parent(p), numbered(base(p), set(have), True))
        elif (have.get(base(p)) or self._made.get(p, (0, {}))[1]).get("dir"):
            return p
        x = self._item(self.call("POST", "/files", {"name": base(p), "mimeType": FOLDER, "parents": [d["id"]]}, supportsAllDrives="true", fields=FIELDS))
        self._names.setdefault(parent(p), {})[x["own"]] = (x["real"], base(p))
        self._dirs.pop(parent(p), None)
        self._made[p] = (time.time(), x)
        return p

    def move(self, a: str, z: str) -> str:
        if a == z:
            return z
        if z.startswith(a + "/"):
            raise DiskError("Папку нельзя положить в саму себя")
        x, up = self.node(a), parent(z)
        if x.get("sec") or x.get("team"):
            raise DiskError("Этот раздел Google менять нельзя")
        q, body, name = {}, {}, base(z)
        if up != parent(a):
            d = self._spot(up)
            if x["can"].get("canMoveItemWithinDrive") is False or not x["parents"]:
                raise DiskError("Это чужой файл, перенести его нельзя. Скачай его и загрузи к себе")
            q = {"addParents": d["id"], "removeParents": ",".join(x["parents"])}
        elif x["can"].get("canRename") is False:
            raise DiskError("Владелец не разрешил переименовывать")
        have = self._look(up, 0)
        n = numbered(name, {k for k, v in have.items() if v["own"] != x["own"]}, x["dir"])
        if n != base(a):
            body["name"] = n[:-len(x["ext"])] if x["ext"] and n.lower().endswith(x["ext"]) and not x["real"].lower().endswith(x["ext"]) else n
        r = self._item(self.call("PATCH", "/files/" + x["own"], body, supportsAllDrives="true", fields=FIELDS, **q))
        self._forget(a)
        for k in (parent(a), up):
            self._dirs.pop(k, None)
        self._names.setdefault(up, {})[r["own"]] = (r["real"], n)
        self._made[join(up, n)] = (time.time(), r)
        return join(up, n)

    def delete(self, p: str) -> None:
        x = self.node(p)
        if parent(p) == "/" + LINK:                                          # only the note about the link goes
            write_json(LINKS_F, [k for k in read_json(LINKS_F, []) or [] if k["id"] not in (x["id"], x["own"])])
        elif x.get("sec") or x.get("team"):
            raise DiskError("Этот раздел Google удалить нельзя")
        elif x["can"].get("canTrash") is False:
            raise DiskError("Это чужой файл: удалить его может только владелец")
        else:
            self.call("PATCH", "/files/" + x["own"], {"trashed": True}, supportsAllDrives="true", fields="id")
        self._forget(p)
        with self._lock:
            c = self._dirs.get(parent(p))
            if c:
                c[1].pop(base(p), None)

    def trash(self) -> dict:
        out = []
        for f in self._all(2000, q="trashed=true and 'me' in owners"):
            if f.get("explicitlyTrashed") is False:                          # lies inside a deleted folder
                continue
            x, t = self._item(f), stamp(f.get("trashedTime"))
            out.append({"id": f["id"], "name": x["real"], "dir": x["dir"], "size": x["size"], "mtime": t or x["mtime"], "from": "",
                        "left": max(0, round(30 - (time.time() - t) / 86400)) if t else None})
        return {"items": sorted(out, key=lambda x: -x["mtime"]), "days": 30, "fixed": True}

    def trash_do(self, what: str, k: str) -> None:
        if what != "empty" and not re.fullmatch(r"[\w-]{5,200}", str(k)):
            raise DiskError("В корзине этого больше нет")
        if what == "empty":
            self.call("DELETE", "/files/trash")
        elif what == "restore":
            self.call("PATCH", "/files/" + k, {"trashed": False}, supportsAllDrives="true", fields="id")
        else:
            self.call("DELETE", "/files/" + k, supportsAllDrives="true")
        self._dirs.clear()

    # ---------------------------------------------------------------- bytes
    def _doc(self, x: dict) -> bytes:
        k = (x["id"], x["mtime"])
        if k not in self._docs:
            if x["web"]:
                raise DiskError("Это открывается только в браузере")
            u = f"{API}/files/{x['id']}/export?" + urllib.parse.urlencode({"mimeType": EXPORT[x["mime"].removeprefix(G)][1]})
            try:
                with self.req("GET", u, headers=self._key(x), timeout=120) as r:
                    b = r.read()
            except (OSError, http.client.HTTPException) as e:
                raise NetError("передача оборвалась") from e
            while self._docs and sum(map(len, self._docs.values())) > 80 << 20:
                self._docs.pop(next(iter(self._docs)))
            self._docs[k] = b
        return self._docs[k]

    def measure(self, p: str, size: int) -> int:
        """The true size of what open() will give."""
        x = self.node(p)
        return len(self._doc(x)) if x.get("doc") else size

    def open(self, p: str, off: int = 0, rng: str = ""):
        x, rng = self.node(p), f"bytes={off}-" if off else rng
        if x["dir"]:
            raise DiskError("Это папка")
        if x["doc"]:
            return _Bytes(self._doc(x), rng)
        if x["can"].get("canDownload") is False:
            raise DiskError(WHY["cannotDownloadFile"])
        return self.req("GET", f"{API}/files/{x['id']}?alt=media&supportsAllDrives=true", headers={**self._key(x), **({"Range": rng} if rng else {})}, timeout=60)

    def link(self, p: str) -> str:
        """For ffmpeg on this computer: Google gives no temporary links, so the bytes go through VG."""
        return f"http://127.0.0.1:{(SUP / 'port').read_text().strip()}/api/disks/raw?d=google&p={urllib.parse.quote(p, safe='')}"

    def picture(self, p: str, w: int) -> bytes:
        x = self.node(p)
        if not x.get("pic"):
            return b""
        with self.req("GET", re.sub(r"=s\d+(-\w+)*$", f"=s{w}", x["pic"]), timeout=30) as r:
            return r.read(40 << 20)

    def send(self, j: dict, p: str, size: int, read) -> str:
        """Google's resumable upload: it says how much it has, a session lives a week (also after VG was restarted: j["up"])."""
        up, off = j.get("up") or {}, 0
        if up.get("p") == p and time.time() - up.get("at", 0) < 6 * 86400:
            off = self._put(up["href"], b"", f"bytes */{size}", p)
            if off == "done":
                j.pop("up", None)
                j["done"] = j["base"] + size
                return p
            if off is None:
                up = {}
        else:
            up = {}
        if not up:
            d = self._spot(parent(p))
            with self.req("POST", UPL + "?uploadType=resumable&supportsAllDrives=true", {"name": base(p), "parents": [d["id"]]}, {"X-Upload-Content-Length": str(size)}) as r:
                href = r.headers.get("Location") or ""
            if not href.startswith("https://www.googleapis.com/"):
                raise DiskError("Google ответил непонятно")
            up, off = {"p": p, "href": href, "at": time.time()}, 0
            j["up"] = up
        piece = 1 << 20
        while True:
            j["done"] = j["base"] + off
            if j["stop"]:
                try:
                    X._http("DELETE", up["href"], follow=False).close()
                except (OSError, http.client.HTTPException):
                    pass
                j.pop("up", None)
                raise Stop
            n = min(piece, size - off)
            b, t = read(off, n) if n else b"", time.time()
            if len(b) != n:
                raise DiskError("Файл изменился во время копирования")
            r = self._put(up["href"], b, f"bytes {off}-{off + n - 1}/{size}" if size else "", p)
            if r == "done":
                j.pop("up", None)
                j["done"] = j["base"] + size
                self._dirs.pop(parent(p), None)
                return p
            if r is None:
                j.pop("up", None)
                raise NetError("Google начал приём заново")
            if r == off and n:
                raise NetError("Google не принял кусок")
            off = r
            piece = int(max(1 << 20, min(32 << 20, len(b) / max(0.1, time.time() - t) * 4))) >> 18 << 18

    def _put(self, href: str, b: bytes, rng: str, p: str):
        """-> how many bytes Google has · "done" · None: the session has died."""
        try:
            X._http("PUT", href, b, {"Content-Length": str(len(b)), **({"Content-Range": rng} if rng else {})}, timeout=120, follow=False).close()
            return "done"
        except urllib.error.HTTPError as e:
            if e.code == 308:
                m = re.fullmatch(r"bytes=0-(\d+)", e.headers.get("Range") or "")
                return int(m[1]) + 1 if m else 0
            if e.code in (404, 410):
                return None
            raise self._why(e) from None

    # ---------------------------------------------------------------- a link from a client
    def by_link(self, u: str) -> str:
        s = urllib.parse.urlsplit(u.strip())
        q = urllib.parse.parse_qs(s.query)
        m = re.search(r"/(?:folders|d)/([\w-]{10,})", s.path)
        i = m[1] if m else (q.get("id") or [""])[0]
        if s.scheme != "https" or s.hostname not in ("drive.google.com", "docs.google.com") or not re.fullmatch(r"[\w-]{10,}", i):
            raise DiskError("Это не ссылка на Google Диск")
        key = (q.get("resourcekey") or [""])[0]
        try:
            x = self._get(i, key if re.fullmatch(r"[\w-]+", key) else None)
        except NetError:
            raise
        except DiskError as e:
            if getattr(e, "code", 0) in (403, 404):
                raise DiskError("Доступа нет. Попроси клиента открыть его для " + (self._t().get("mail") or "твоей почты")) from None
            raise
        old = [k for k in read_json(LINKS_F, []) or [] if k["id"] != i]
        _private(LINKS_F, [{"id": i, "key": x.get("key")}, *old][:200])
        n = next((n for n, y in self._look("/" + LINK, 0).items() if y["own"] == x["own"]), None)
        if not n:
            raise DiskError("На Google Диске этого больше нет")
        return join("/" + LINK, n) if x["dir"] else "/" + LINK


D = X.D["google"] = Google()


# ------------------------------------------------------------------ signing in
def token_req(b: dict) -> dict:
    k = client()
    if not k:
        raise DiskError("Нет ключа приложения Google")
    data = urllib.parse.urlencode({**b, "client_id": k["id"], **({"client_secret": k["secret"]} if k.get("secret") else {})}).encode()
    try:
        with X._http("POST", TOKEN, data, {"Content-Type": "application/x-www-form-urlencoded"}) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            kind = json.loads(e.read().decode("utf-8")).get("error") or ""
        except (ValueError, AttributeError):
            kind = ""
        if e.code >= 500 or e.code == 429:
            raise NetError("Google не отвечает") from None
        err = DiskError({"invalid_grant": "Вход устарел, войди ещё раз", "invalid_client": "Ключ приложения Google не подошёл"}.get(kind) or f"Google не пустил ({kind or e.code})")
        err.kind = kind
        raise err from None
    except (OSError, ValueError) as e:
        raise NetError("Нет связи с Google") from e


def save_token(t: dict, **more) -> None:
    if not t.get("access_token"):
        raise DiskError("Google ответил непонятно")
    old = read_json(TOK_F, {}) or {}
    _private(TOK_F, {**old, **more, "access_token": t["access_token"], "refresh_token": t.get("refresh_token") or old.get("refresh_token"),
                     "until": time.time() + float(t.get("expires_in") or 3000)})


_in: dict = {}                      # the sign-in under way: {"state", "error", "srv"}


def _page(text: str, sub: str) -> bytes:
    return (f"<!doctype html><meta charset=utf-8><title>VG</title><body style='margin:0;height:100vh;display:grid;place-content:center;text-align:center;"
            f"background:#0b0b0b;color:#fff;font:16px -apple-system,Segoe UI,sans-serif'><h2 style='margin:0 0 8px'>{html.escape(text)}</h2>"
            f"<p style='margin:0;color:#8a8a8a'>{html.escape(sub)}</p>").encode("utf-8")


def _finish(me: dict, q: dict, back: str) -> None:
    if q.get("error"):
        raise DiskError("Вход отменён" if q["error"] == "access_denied" else f"Google не пустил ({q['error'][:60]})")
    t = token_req({"grant_type": "authorization_code", "code": q.get("code") or "", "code_verifier": me["v"], "redirect_uri": back})
    if SCOPE not in (t.get("scope") or SCOPE).split():
        raise DiskError("Войди ещё раз и поставь галочку доступа к Google Диску")
    if not t.get("refresh_token"):
        raise DiskError("Google не дал постоянный вход, попробуй ещё раз")
    D.reset()
    save_token(t)
    try:
        save_token(t, mail=D.space()["mail"])
    except NetError:
        pass
    except DiskError:
        TOK_F.unlink(missing_ok=True)
        raise


def begin() -> str:
    """Listens on 127.0.0.1 for Google's answer; -> the address to open."""
    k = client()
    if not k:
        raise DiskError("Вход в Google появится в следующем обновлении")
    old = _in.pop("srv", None)
    if old:
        threading.Thread(target=old.shutdown, daemon=True).start()
    me = {"v": secrets.token_urlsafe(64)[:96], "s": secrets.token_urlsafe(24)}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            if u.path != "/" or not secrets.compare_digest(q.get("state", ""), me["s"]):
                self.send_error(404)
                return
            try:
                _finish(me, q, back)
                _in["error"], b = "", _page("Google Диск подключён", "Вернись в VG, эту страницу можно закрыть")
            except DiskError as e:
                _in["error"], b = str(e), _page("Не получилось войти", str(e))
            except Exception as e:  # noqa: BLE001
                log("[google] sign-in:", type(e).__name__)
                _in["error"], b = "Не получилось войти", _page("Не получилось войти", "Попробуй ещё раз")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            _in["wait"] = False
            threading.Thread(target=srv.shutdown, daemon=True).start()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    back = f"http://127.0.0.1:{srv.server_address[1]}"
    _in.update(srv=srv, wait=True, error="")

    def run():
        t = threading.Timer(900, srv.shutdown)
        t.daemon = True
        t.start()
        srv.serve_forever()
        srv.server_close()
        t.cancel()
        if _in.get("srv") is srv:
            _in.update(srv=None, wait=False)
    threading.Thread(target=run, daemon=True, name="google-login").start()
    ch = base64.urlsafe_b64encode(hashlib.sha256(me["v"].encode()).digest()).decode().rstrip("=")
    return AUTH + "?" + urllib.parse.urlencode({"client_id": k["id"], "redirect_uri": back, "response_type": "code", "scope": SCOPE, "state": me["s"], "code_challenge": ch,
                                                "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent select_account"})


@bp.post("/api/disks/google/login")
def google_login():
    return _go(lambda: open_path(begin()))


@bp.post("/api/disks/google/wait")
def google_wait():
    return jsonify(ok=True, on=D.on(), wait=bool(_in.get("wait")), error=_in.get("error") or "")


@bp.post("/api/disks/google/logout")
def google_logout():
    TOK_F.unlink(missing_ok=True)
    LINKS_F.unlink(missing_ok=True)
    D.reset()
    return jsonify(ok=True)


@bp.post("/api/disks/google/link")
def google_link():
    b = request.get_json(silent=True) or {}
    return _go(lambda: {"path": D.by_link(str(b.get("url") or ""))})


@bp.post("/api/disks/google/web")
def google_web():
    """The file on Google's own page: documents are edited there."""
    b = request.get_json(silent=True) or {}

    def f():
        u = D.node(norm(b.get("p"))).get("url") or ""
        if not re.match(r"https://(drive|docs)\.google\.com/", u) and not re.match(r"https://[\w.-]+\.google\.com/", u):
            raise DiskError("У этого файла нет страницы")
        open_path(u)
    return _go(f)
