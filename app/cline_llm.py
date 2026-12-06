"""The model server for Cline Desktop (HIV-15: Qwen3.6-27B on 127.0.0.1:47621, started by ~/VG/cline/cline_model.py,
independent of VG). VG only knows whether it runs, so ONE heavy model is resident at a time: IMG (FLUX) and Local AI
refuse to load next to it, and the launcher asks VG (/api/local/unload) to free IMG / Local AI before it loads."""
from __future__ import annotations

import json
import os

from .common import SUP

STATE = SUP / "cline_llm.json"
STOP_HINT = "закрой Cline (Cline Qwen выгрузит модель) или ~/VG/.venv/bin/python ~/VG/cline/cline_model.py stop"


def running() -> dict | None:
    try:
        s = json.loads(STATE.read_text())
        os.kill(int(s["pid"]), 0)
        return s
    except Exception:  # noqa: BLE001
        return None


def assert_free(what: str) -> None:
    """Raise if Cline's Qwen3.6-27B server is loaded (16+ GB): `what` wants memory."""
    if running():
        raise RuntimeError(f"Сейчас в памяти модель для Cline (Qwen3.6-27B, ~17 ГБ) — {what} не запускаю рядом с ней. "
                           f"Остановить: {STOP_HINT}")
