"""Voice input for Qwen Chat: VG's mic helper records a wav, VG's GigaAM worker (engines/gm_worker.py, ~/GigaAM venv) transcribes it.
The GigaAM worker starts on the first mic press and stops after IDLE_S without use (it holds a torch model)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIC_APP = ROOT / "helpers" / "VG Mic.app"
GIGA_ROOT = Path.home() / "GigaAM"
GIGA_PY = str(GIGA_ROOT / ".venv" / "bin" / "python")
WORKER = ROOT / "engines" / "gm_worker.py"
IDLE_S = 150.0
TS_MARK = re.compile(r"\[\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*(?:[-–—>]+\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*)?\]\s*")


def dictation_text(raw: str) -> str:
    t = TS_MARK.sub(" ", str(raw or ""))
    return re.sub(r"\s+", " ", t).strip()


class MicRecorder:
    """Records through the signed 'VG Mic.app' helper (it owns the microphone permission). Protocol: args wav + stop-file;
    the helper writes <wav>.done when finished or <wav>.denied if the permission is missing."""

    def __init__(self, workdir: Path, app: Path = MIC_APP):
        self.dir, self.app, self.cur = Path(workdir), Path(app), None

    def available(self) -> bool:
        return self.app.exists()

    def start(self) -> str:
        self.dir.mkdir(parents=True, exist_ok=True)
        for f in self.dir.iterdir():
            f.unlink(missing_ok=True)
        rid = uuid.uuid4().hex[:8]
        wav, stopf = self.dir / f"{rid}.wav", self.dir / f"{rid}.stop"
        subprocess.Popen(["open", "-g", "-n", "-a", str(self.app), "--args", str(wav), str(stopf)])
        self.cur = {"id": rid, "wav": wav, "stop": stopf}
        return rid

    def stop(self) -> Path:
        """-> wav path; ValueError(message) when nothing usable was recorded."""
        if not self.cur:
            raise ValueError("запись не идёт")
        wav, stopf = self.cur["wav"], self.cur["stop"]
        stopf.write_text("stop")
        done, denied = Path(str(wav) + ".done"), Path(str(wav) + ".denied")
        t0 = time.time()
        while time.time() - t0 < 8 and not done.exists() and not denied.exists():
            time.sleep(0.1)
        self.cur = None
        if denied.exists():
            raise ValueError("Нет доступа к микрофону: Настройки → Конфиденциальность → Микрофон → VG Mic")
        if not wav.exists() or wav.stat().st_size < 4000:
            raise ValueError("запись пустая — говори чуть дольше")
        return wav

    def cancel(self) -> None:
        if self.cur:
            try:
                self.cur["stop"].write_text("stop")
            except OSError:
                pass
            self.cur = None


class GigaWorker:
    def __init__(self, data: Path, cmd: list[str] | None = None, state: Path | None = None):
        self.data, self.proc, self.port, self.last = Path(data), None, None, 0.0
        self.cmd = cmd                       # tests: [python, fake_worker.py]; real: built in start()
        self.state = state or (self.data.parent / "gigaam_worker.json")
        self.lock = threading.Lock()
        threading.Thread(target=self._reaper, daemon=True).start()

    @staticmethod
    def _port() -> int:
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ensure(self) -> int:
        with self.lock:
            if self.alive() and self.port:
                return self.port
            self.data.mkdir(parents=True, exist_ok=True)
            self.port = self._port()
            if self.cmd:
                argv = self.cmd + ["--port", str(self.port), "--data", str(self.data)]
            else:
                argv = [GIGA_PY, str(WORKER), "--port", str(self.port), "--data", str(self.data)]
            env = dict(os.environ, PYTHONUNBUFFERED="1",
                       PATH=f"{GIGA_ROOT / '.venv' / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin")
            log = open(self.data.parent / "gigaam.log", "ab")
            self.proc = subprocess.Popen(argv, cwd=str(GIGA_ROOT) if GIGA_ROOT.exists() else None, stdout=log,
                                         stderr=subprocess.STDOUT, env=env, start_new_session=True)
            self.state.write_text(json.dumps({"pid": self.proc.pid, "port": self.port}))
            self.last = time.time()
            return self.port

    def _http(self, method: str, path: str, body=None, timeout=10):
        port = self.ensure()
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")

    def transcribe(self, wav: Path, timeout: float = 180) -> str:
        t0 = time.time()
        jid = None
        while time.time() - t0 < 90 and jid is None:       # the model may still be loading: the worker answers 409 / refuses
            try:
                r = self._http("POST", "/api/transcribe", {"path": str(wav)})
                if r.get("ok"):
                    jid = r["job_id"]
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)
        if not jid:
            raise ValueError("GigaAM не успел запуститься, попробуй ещё раз")
        while time.time() - t0 < timeout:
            time.sleep(0.4)
            self.last = time.time()
            try:
                job = self._http("GET", f"/api/job/{jid}", timeout=5).get("job") or {}
            except Exception:  # noqa: BLE001
                continue
            if job.get("status") == "done":
                return dictation_text(job.get("text") or "")
            if job.get("status") == "error":
                raise ValueError(job.get("error") or "не получилось расшифровать")
        raise ValueError("расшифровка заняла слишком долго")

    def warm(self) -> None:
        threading.Thread(target=lambda: self.ensure(), daemon=True).start()

    def stop(self) -> None:
        if self.alive():
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    self.proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        self.proc = None
        try:
            self.state.unlink()
        except OSError:
            pass

    def _reaper(self) -> None:
        while True:
            time.sleep(15)
            if self.alive() and time.time() - self.last > IDLE_S:
                self.stop()


def kill_stale_worker(state: Path) -> None:
    """Used by the quit watcher: the worker is a child of the app, which may be gone already."""
    try:
        pid = int(json.loads(Path(state).read_text())["pid"])
        os.killpg(os.getpgid(pid), 15)
    except Exception:  # noqa: BLE001
        pass
    try:
        Path(state).unlink()
    except OSError:
        pass
