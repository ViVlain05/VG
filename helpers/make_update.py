"""Build (and publish) a VG update — run on Dima's Mac from ~/VG:

  .venv/bin/python helpers/make_update.py 1.1.0 "Что нового одной строкой" [--app-min 1.1.0] [--publish]

One .vgupdate serves the Mac .app and the Windows VG.exe alike (pure code: both run it from their data folder).
--app-min X: this code needs Python packages that only a new VG.app / VG.exe (version X+) carries — older installs refuse
it with «download the new VG» (build those with helpers/build_mac.sh / helpers/build_win.ps1 and ship them first).

1. VERSION in the last commit must already say 1.1.0 (commit it first).
2. payload.zip = `git archive HEAD` of the code folders (never data, never .venv).
3. update.sig = Ed25519 with the release key ~/.config/vg-release/ed25519.seed (made on the first run, keep it safe:
   without it no update can be signed; with it anyone could sign one).
4. -> ~/VG-releases/VG-1.1.0.vgupdate + latest.json. --publish uploads both to GitHub Releases of update.FEED_REPO
   (token: ~/.config/vg-release/github_token, a fine-grained token with Contents: read/write on that repo only)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import ed25519, update  # noqa: E402

KEYDIR = Path.home() / ".config" / "vg-release"
OUT = Path.home() / "VG-releases"


def seed() -> bytes:
    f = KEYDIR / "ed25519.seed"
    if not f.exists():
        KEYDIR.mkdir(parents=True, exist_ok=True)
        os.chmod(KEYDIR, 0o700)
        f.write_bytes(os.urandom(32))
        os.chmod(f, 0o600)
        print("new release key:", f)
    return f.read_bytes()


# Never leaves Dima's Mac — not in update packages, not in the public GitHub copy: his notes and personal setup
# (the full description with his name, the VM client, the home-PC server, his own launcher with his paths).
PRIVATE = ("AGENTS.md", "docs/", "vm-client/", "server/", "bundle/VG", "launcher/VG.sh.bak")


def is_private(path: str) -> bool:
    return any(path == p or (p.endswith("/") and path.startswith(p)) for p in PRIVATE)


def public_zip(paths: list[str]) -> bytes:
    """git archive HEAD of these paths, minus PRIVATE."""
    raw = subprocess.run(["git", "archive", "--format=zip", "HEAD", *paths], cwd=ROOT, capture_output=True,
                         check=True).stdout
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if not is_private(info.filename):
                zout.writestr(info, zin.read(info))
    return out.getvalue()


def export(dest: Path) -> None:
    """The public copy of the repo (for GitHub): everything committed, minus PRIVATE."""
    with zipfile.ZipFile(io.BytesIO(public_zip(["."]))) as z:
        z.extractall(dest)
    print("exported to", dest)


def build(ver: str, notes: str, app_min: str = "") -> tuple[Path, dict]:
    head_ver = subprocess.run(["git", "show", "HEAD:VERSION"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if head_ver != ver:
        sys.exit(f"VERSION в последнем коммите = {head_ver or 'нет'}, а собираю {ver}: закоммить VERSION")
    dirs = [d for d in update.CODE_DIRS if (ROOT / d).exists()] + ["VERSION"]
    payload = public_zip(dirs)
    meta = {"version": ver, "notes": notes, **({"app_min": app_min} if app_min else {})}
    sig = ed25519.sign(seed(), hashlib.sha256(payload).digest() + b"|" + ver.encode())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("update.json", json.dumps(meta, ensure_ascii=False))
        z.writestr("update.sig", sig)
        z.writestr("payload.zip", payload)
    OUT.mkdir(exist_ok=True)
    pkg = OUT / f"VG-{ver}.vgupdate"
    pkg.write_bytes(buf.getvalue())
    update.read_package(pkg.read_bytes())                       # the app's own check must accept it
    latest = {"version": ver, "notes": notes, "sha256": hashlib.sha256(pkg.read_bytes()).hexdigest(),
              "url": f"https://github.com/{update.FEED_REPO}/releases/download/v{ver}/{pkg.name}"}
    (OUT / "latest.json").write_text(json.dumps(latest, ensure_ascii=False, indent=1))
    print(f"ok: {pkg} ({pkg.stat().st_size // 1024} КБ)")
    return pkg, latest


def gh(method: str, url: str, token: str, data: bytes | None = None, ctype: str = "application/json") -> dict:
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "Content-Type": ctype,
        "User-Agent": "VG-release"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read() or b"{}")


def publish(pkg: Path, latest: dict) -> None:
    if not update.FEED_REPO:
        sys.exit("update.FEED_REPO пуст")
    tf = KEYDIR / "github_token"
    token = tf.read_text().strip() if tf.exists() else subprocess.run(   # else the gh CLI's own login
        ["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()
    api = f"https://api.github.com/repos/{update.FEED_REPO}"
    rel = gh("POST", f"{api}/releases", token, json.dumps(
        {"tag_name": f"v{latest['version']}", "name": f"VG {latest['version']}", "body": latest["notes"]}).encode())
    up = rel["upload_url"].split("{")[0]
    for name, data in ((pkg.name, pkg.read_bytes()), ("latest.json", (OUT / "latest.json").read_bytes())):
        gh("POST", f"{up}?name={name}", token, data, "application/octet-stream")
    print("published:", rel["html_url"])


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--export":
        export(Path(sys.argv[2]))
        sys.exit()
    if len(sys.argv) >= 2 and sys.argv[1] == "--pubkey":
        print(ed25519.public_key(seed()).hex())
        sys.exit()
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    am = sys.argv[sys.argv.index("--app-min") + 1] if "--app-min" in sys.argv[:-1] else ""
    p, l = build(sys.argv[1], sys.argv[2], am)
    if "--publish" in sys.argv:
        publish(p, l)
