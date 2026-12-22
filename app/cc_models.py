"""Which Claude models the picker offers (Dima, 2026-12-22: Opus 5.6 came out and VG didn't show it — the list was only in
the code). VG asks the server on every start and every 6 h: GET /hub/models -> Anthropic's own list for this plan. The last
answer is kept in cc/models.json, so the picker is right from the first frame and without a connection.

What is shown: the models from cc.MODEL_LIST that still exist + everything newer in the same family + new families.
Haiku stays out (Dima's choice), old versions don't come back. Nobody's pick is switched to a newer model by itself."""
from __future__ import annotations

import re
import threading
import time

from .common import log, read_json, write_json

EVERY = 6 * 3600
_ID = re.compile(r"^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?$")       # no dated snapshots (…-20251101)
HIDE = ("haiku",)


def parse(mid: str) -> tuple[str, tuple[int, int]] | None:
    m = _ID.match(str(mid or ""))
    return (m.group(1), (int(m.group(2)), int(m.group(3) or 0))) if m else None


def merged(base: list[tuple], rows: list[dict]) -> list[tuple]:
    """(key, label, note) top to bottom: Sonnet, Opus, new families, Fable last; newest first inside a family."""
    live = {}
    for r in rows or []:
        p = parse(r.get("id"))
        if p and p[0] not in HIDE:
            live[r["id"]] = str(r.get("name") or r["id"]).removeprefix("Claude ").strip()[:40] or r["id"]
    if not live:
        return list(base)
    top: dict[str, tuple] = {}
    for k, _l, _n in base:
        f, v = parse(k)
        top[f] = max(top.get(f, (0, 0)), v)
    out = {k: (k, label, note) for k, label, note in base if k in live}
    for k, label in live.items():
        f, v = parse(k)
        if k not in out and v > top.get(f, (0, 0)):
            out[k] = (k, label, "")
    if not out:
        return list(base)
    rank = {"sonnet": 0, "opus": 1, "fable": 9}
    fams = sorted({parse(k)[0] for k in out}, key=lambda f: (rank.get(f, 5), f))
    return [out[k] for f in fams for k in sorted((k for k in out if parse(k)[0] == f), key=lambda k: parse(k)[1], reverse=True)]


def _file():
    from . import cc
    return cc.CC / "models.json"


def load_cached() -> None:
    from . import cc
    d = read_json(_file(), {}) or {}
    if isinstance(d.get("models"), list):
        cc.set_models(d["models"])


def refresh() -> bool:
    from . import cc, hub
    try:
        rows = hub.models()
    except Exception as e:  # noqa: BLE001 — no server, an old server: the cached / built-in list stays
        log("[models]", e)
        return False
    if not rows:
        return False
    was = cc.MODELS
    cc.CC.mkdir(parents=True, exist_ok=True)
    write_json(_file(), {"models": rows, "t": time.time()})
    cc.set_models(rows)
    new = [k for k in cc.MODELS if k not in was]
    log("[models] checked:", len(cc.MODELS), "in the picker" + (", new: " + ", ".join(new) if new else ""))
    return True


def start() -> None:
    load_cached()

    def loop():
        wait = 5
        while True:
            ok = refresh()
            wait = EVERY if ok else min(1800, wait * 4)          # the PC may still be waking up
            time.sleep(wait)
    threading.Thread(target=loop, name="cc-models", daemon=True).start()
