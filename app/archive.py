"""ZIP, RAR, 7z, TAR: look inside, take one file out, unpack (Dima, 2026-12-25). ZIP through Python (it also repairs Russian names
of archives made on Windows), the rest through the system's own tar (libarchive: macOS and Windows 10+ have it). The server uses its
copy of this file (tests check they are equal)."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

EXT = (".zip", ".rar", ".7z", ".tar", ".tgz", ".tar.gz", ".tar.bz2", ".tar.xz", ".cbz", ".cbr")
MOST = 20_000                                                               # files in one archive
WIN = sys.platform == "win32"
TAR = r"C:\Windows\System32\tar.exe" if WIN else "/usr/bin/tar"
FLAGS = {"creationflags": 0x08000000} if WIN else {}
BAD = re.compile(r'[<>:"|?*\\\x00-\x1f]')


class ArchiveError(RuntimeError):
    pass


def stem(name: str) -> str:
    n = next((name[: -len(e)] for e in sorted(EXT, key=len, reverse=True) if name.lower().endswith(e)), name)
    return n.rstrip(". ") or "Архив"


def _name(i: zipfile.ZipInfo) -> str:
    if i.flag_bits & 0x800:
        return i.filename
    try:
        b = i.filename.encode("cp437")
    except UnicodeEncodeError:
        return i.filename
    for c in ("utf-8", "cp866"):                                            # macOS writes UTF-8 without the mark, Windows writes DOS Russian
        try:
            return b.decode(c)
        except UnicodeDecodeError:
            pass
    return i.filename


def safe(name: str) -> str | None:
    """A path that stays inside the folder; None = skip it."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or ".." in parts or parts[0] == "__MACOSX" or parts[-1] == ".DS_Store" or parts[-1].startswith("._"):
        return None
    return "/".join((BAD.sub("_", p).rstrip(". ") or "_")[:200] for p in parts)


def _zip(f: Path) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(f)
    except (zipfile.BadZipFile, OSError) as e:
        raise ArchiveError("Архив повреждён или скачан не целиком") from e


def _is_zip(f: Path) -> bool:
    return f.name.lower().endswith((".zip", ".cbz"))


def _tar(*a: str, timeout: float = 60) -> bytes:
    try:
        r = subprocess.run([TAR, *a], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, env=_env(), **FLAGS)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ArchiveError("Архив не открылся") from e
    if r.returncode:
        t = r.stderr.decode("utf-8", "replace").lower()
        raise ArchiveError("Архив под паролем, VG такие пока не открывает" if "encrypt" in t or "passphrase" in t or "password" in t else "Архив повреждён или такого вида VG не знает")
    return r.stdout


def _env() -> dict:
    import os
    return {**os.environ, "LC_ALL": "en_US.UTF-8"}


LINE = re.compile(r"^(\S)\S*\s+\S+\s+\S+\s+\S+\s+(\d+)\s+\S+\s+\S+\s+\S+ (.*)$")


def _tar_items(f: Path) -> list[tuple[str, bool, int]]:
    """(name in the archive, folder?, size), in the archive's order."""
    out = []
    raw = _tar("-tvf", str(f))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp866" if WIN else "utf-8", "replace")
    for s in text.splitlines():
        m = LINE.match(s)
        if m:
            out.append((m[3].split(" -> ")[0] if m[1] == "l" else m[3], m[1] == "d" or m[3].endswith("/"), int(m[2]) if m[1] == "-" else (0 if m[1] == "d" else -1)))
        if len(out) > MOST:
            raise ArchiveError("В архиве слишком много файлов")
    return out


def listing(f: Path) -> list[dict]:
    """[{n, name: path/inside, dir, size}]; n = the number of the entry, used to take it out."""
    out = []
    if _is_zip(f):
        with _zip(f) as z:
            inf = z.infolist()
            if len(inf) > MOST:
                raise ArchiveError("В архиве слишком много файлов")
            for n, i in enumerate(inf):
                if (s := safe(_name(i))) and (i.external_attr >> 28) != 0xA:       # 0xA = a link
                    out.append({"n": n, "name": s, "dir": i.is_dir(), "size": i.file_size, "lock": bool(i.flag_bits & 1)})
    else:
        for n, (name, d, size) in enumerate(_tar_items(f)):
            if size >= 0 and (s := safe(name)):
                out.append({"n": n, "name": s, "dir": d, "size": size, "lock": False})
    return out


def _pour(src, dst: Path, left: int) -> int:
    """Copies no more than promised: a «zip bomb» stops here."""
    n = 0
    with open(dst, "wb") as o:
        while b := src.read(1 << 20):
            n += len(b)
            if n > left:
                raise ArchiveError("Архив больше, чем в нём написано")
            o.write(b)
    return n


def _free(p: Path) -> Path:
    n, q = 2, p
    while q.exists():
        q = p.with_name(f"{p.stem} ({n}){p.suffix}")
        n += 1
    return q


def one(f: Path, n: int, out: Path, most: int = 2 << 30) -> Path:
    """One file of the archive into the folder `out` (made once)."""
    x = next((x for x in listing(f) if x["n"] == n and not x["dir"]), None)
    if not x:
        raise ArchiveError("В архиве этого файла нет")
    if x["lock"]:
        raise ArchiveError("Архив под паролем, VG такие пока не открывает")
    if x["size"] > most:
        raise ArchiveError("Файл слишком большой для просмотра, распакуй архив")
    dst = out / x["name"].rsplit("/", 1)[-1]
    if dst.exists() and dst.stat().st_size == x["size"]:
        return dst
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / f".{threading.get_ident()}.tmp"
    try:
        if _is_zip(f):
            with _zip(f) as z, z.open(z.infolist()[n]) as s:
                _pour(s, tmp, x["size"])
        else:
            raw = _tar_items(f)[n][0]
            p = subprocess.Popen([TAR, "-xOf", str(f), "--", re.sub(r"([\\*?\[\]])", r"\\\1", raw)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=_env(), **FLAGS)
            try:
                _pour(p.stdout, tmp, x["size"])
            finally:
                p.kill()
                p.wait()
        if tmp.stat().st_size != x["size"]:
            raise ArchiveError("Файл из архива вышел не целиком")
        tmp.replace(dst)
    except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError) as e:
        raise ArchiveError("Файл из архива не достался") from e
    finally:
        tmp.unlink(missing_ok=True)
    return dst


def unpack(f: Path, d: Path, total: int) -> None:
    """Everything into the (empty) folder d; never outside it and never more than the archive promised."""
    left = total + (1 << 20)
    if _is_zip(f):
        with _zip(f) as z:
            inf = z.infolist()
            for x in listing(f):
                if x["lock"]:
                    raise ArchiveError("Архив под паролем, VG такие пока не открывает")
                q = d.joinpath(*x["name"].split("/"))
                if x["dir"]:
                    q.mkdir(parents=True, exist_ok=True)
                    continue
                q.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with z.open(inf[x["n"]]) as s:
                        left -= _pour(s, _free(q), left)
                except (zipfile.BadZipFile, NotImplementedError, EOFError, RuntimeError) as e:
                    raise e if isinstance(e, ArchiveError) else ArchiveError("Архив повреждён или скачан не целиком") from e
        return
    listing(f)
    p = subprocess.Popen([TAR, "-xf", str(f), "-C", str(d), "--no-same-permissions"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=_env(), **FLAGS)
    while True:
        try:
            p.wait(1.5)
            break
        except subprocess.TimeoutExpired:
            if sum(x.lstat().st_size for x in d.rglob("*") if x.is_file()) > left:
                p.kill()
                p.wait()
                raise ArchiveError("Архив больше, чем в нём написано") from None
    if p.returncode:
        raise ArchiveError("Архив повреждён, под паролем или такого вида VG не знает")
    for x in list(d.rglob("*")):                                            # links could point outside the folder
        if x.is_symlink():
            x.unlink()
    shutil.rmtree(d / "__MACOSX", ignore_errors=True)
