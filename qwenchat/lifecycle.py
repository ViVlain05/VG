"""Model lifecycle for Qwen Chat — the same server and the same rules as Cline Qwen (cline/cline_model.py):
start (unload VG models, refuse during renders, memory check), shared proxy on :47621, leases so that whichever app closes
LAST unloads the model."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEASE = "qwenchat"


def load_cm():
    import sys
    if "cline_model" in sys.modules:
        return sys.modules["cline_model"]
    spec = importlib.util.spec_from_file_location("cline_model", ROOT / "cline" / "cline_model.py")
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules.setdefault("cline_model", mod)
    spec.loader.exec_module(mod)
    return sys.modules["cline_model"]


def cline_gui_running() -> bool:
    return subprocess.run(["pgrep", "-x", "cline-app"], capture_output=True).returncode == 0


class Lifecycle:
    def __init__(self, cm=None):
        self.cm = cm or load_cm()
        self.lock = threading.Lock()
        self.st = {"state": "idle", "message": "", "kind": None, "can_force": False, "since": time.time()}
        self.log: list[str] = []
        self.thread = None

    # ---- public
    def status(self) -> dict:
        with self.lock:
            st = dict(self.st)
        if st["state"] != "loading":
            up = bool(self.cm.state()) and self.cm.healthy()
            if up:
                st.update(state="ready", message="", kind=None, can_force=False)
            elif st["state"] == "ready":
                st.update(state="idle", message="Модель выгружена (простой) — загружу при следующем сообщении")
        st["log"] = self.log[-3:]
        return st

    def start(self, force: bool = False) -> dict:
        with self.lock:
            if self.st["state"] == "loading":
                return dict(self.st)
            self.st = {"state": "loading", "message": "Загружаю модель Qwen3.6-27B… обычно 1–3 минуты",
                       "kind": None, "can_force": False, "since": time.time()}
        self.log = []
        self.thread = threading.Thread(target=self._run, args=(force,), daemon=True)
        self.thread.start()
        return self.status()

    def stop(self, keep_if_cline=True) -> str:
        """On app quit. Returns what happened."""
        try:
            self.cm.lease_clear(LEASE)
        except Exception:  # noqa: BLE001
            pass
        if keep_if_cline and cline_gui_running():
            return "kept (Cline is open)"
        self.cm.cmd_stop()
        return "stopped"

    # ---- internals
    def _run(self, force: bool) -> None:
        cm = self.cm
        old_say = cm.say
        cm.say = lambda *a: (self.log.append(" ".join(str(x) for x in a)), old_say(*a))
        try:
            self.cm.lease_set(LEASE)
            code = cm.cmd_start(["--force"] if force else [])
            ref = getattr(cm, "REFUSAL", None)
            with self.lock:
                if code == 0:
                    self.st.update(state="ready", message="", kind=None, can_force=False)
                elif ref:
                    kind, msg = ref
                    self.st.update(state="refused", message=msg, kind=kind, can_force=(kind == "memory"))
                else:
                    self.st.update(state="error", message="Не удалось запустить модель. " + (self.log[-1] if self.log else ""),
                                   kind="failed", can_force=False)
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self.st.update(state="error", message=f"Ошибка запуска: {e}", kind="failed", can_force=False)
        finally:
            cm.say = old_say
