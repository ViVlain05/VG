"""Start / stop / status of the local model for Cline Desktop: Qwen3.6-27B (MLX 4-bit) on http://127.0.0.1:47621/v1.
Run with ~/VG/.venv/bin/python (see the .command files).  Commands: start [--think] [--idle N] [--force] [--open] | stop | status | test
One heavy model at a time: before loading it frees VG's IMG / Local AI models (refuses while VG is generating or while a
render is running / memory is too low — --force overrides memory, never a render)."""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
ROOT = Path(__file__).resolve().parent.parent
SUP = HOME / "Library" / "Application Support" / "VG"
MODEL = SUP / "models" / "Qwen3.6-27B-4bit"
STATE = SUP / "cline_llm.json"
LOG = SUP / "models" / "cline_server.log"
PORT = 47621
BASE = f"http://127.0.0.1:{PORT}/v1"
NEED_GB = 17.0                          # weights ~15.5 + KV @32K 2.1 (+ prefill buffers); Metal limit here: 19.07 GB
SERVE = ROOT / "cline" / "cline_serve.py"
PY_MLX = ROOT / ".venv-mlx" / "bin" / "python"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "cline"))
from ids import PUBLIC_MODEL_ID, MLX_MODEL_ID, BASE_URL as IDS_BASE  # noqa: E402

# Last start refusal for the one-click app: (kind, message). kinds: memory, render, vg, missing, failed.
REFUSAL = None


def say(*a):
    print(*a, flush=True)


def complete() -> bool:
    idx = MODEL / "model.safetensors.index.json"
    try:
        files = set(json.loads(idx.read_text())["weight_map"].values())
    except Exception:  # noqa: BLE001
        return False
    return bool(files) and all((MODEL / f).is_file() for f in files) and (MODEL / "config.json").is_file() \
        and not list(MODEL.glob("**/*.incomplete"))


CLIENTS = SUP / "cline_clients"            # one tiny file per app that uses the shared server (Qwen Chat, ...)


def lease_set(name: str, pid: int | None = None) -> None:
    CLIENTS.mkdir(parents=True, exist_ok=True)
    (CLIENTS / f"{name}.json").write_text(json.dumps({"pid": pid or os.getpid(), "t": time.time()}))


def lease_clear(name: str) -> None:
    try:
        (CLIENTS / f"{name}.json").unlink()
    except OSError:
        pass


def lease_alive(name: str) -> bool:
    try:
        os.kill(int(json.loads((CLIENTS / f"{name}.json").read_text())["pid"]), 0)
        return True
    except Exception:  # noqa: BLE001
        return False


def state() -> dict | None:
    try:
        s = json.loads(STATE.read_text())
        os.kill(int(s["pid"]), 0)
        return s
    except Exception:  # noqa: BLE001
        return None


def http(url: str, body=None, timeout=5.0):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def healthy() -> bool:
    try:
        http(f"http://127.0.0.1:{PORT}/health", timeout=2)
        return True
    except Exception:  # noqa: BLE001
        return False


def vg_port() -> int | None:
    try:
        return int((SUP / "port").read_text().strip())
    except Exception:  # noqa: BLE001
        return None


def free_vg() -> str | None:
    """Ask a running VG to unload IMG / Local AI. Returns a refusal reason, or None."""
    p = vg_port()
    if not p:
        return None
    try:
        act = http(f"http://127.0.0.1:{p}/api/activity", timeout=3)
    except Exception:  # noqa: BLE001
        return None                      # VG not running
    busy = [k for k in ("img", "cc") if act.get(k)]
    if busy:
        return "VG сейчас занят (" + ", ".join(busy) + ") — дождись конца или нажми там «Стоп»"
    try:
        http(f"http://127.0.0.1:{p}/api/local/unload", {}, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return "Local AI / IMG в VG сейчас работают — дождись конца ответа"
    except Exception:  # noqa: BLE001
        pass
    return None


def cmd_status() -> int:
    s = state()
    up = bool(s) and healthy()
    out = {"running": up, "starting": bool(s) and not up, "base_url": BASE, "model_id": PUBLIC_MODEL_ID,
           "model_installed": complete(), "think": (s or {}).get("think"), "pid": (s or {}).get("pid")}
    say(json.dumps(out, ensure_ascii=False))
    return 0 if up else 1


def cmd_stop() -> int:
    s = state()
    if not s:
        say("Сервер для Cline не запущен")
        return 0
    try:
        os.kill(int(s["pid"]), signal.SIGTERM)
    except OSError:
        pass
    t = time.time()
    while time.time() - t < 30 and state():
        time.sleep(0.3)
    say("Остановлен — память освобождена" if not state() else "Не остановился за 30 с (pid %s)" % s["pid"])
    return 0 if not state() else 1


def refuse(kind: str, msg: str, code: int = 2) -> int:
    global REFUSAL
    REFUSAL = (kind, msg)
    say(msg)
    return code


def cmd_start(argv) -> int:
    global REFUSAL
    REFUSAL = None
    force, think, opn = "--force" in argv, "--think" in argv, "--open" in argv
    idle = 30.0
    if "--idle" in argv:
        idle = float(argv[argv.index("--idle") + 1])
    if state() and healthy():
        say(f"Уже запущен: {BASE}")
        if opn:
            open_cline()
        return 0
    if not complete():
        return refuse("missing", f"Модель Qwen3.6-27B ещё не докачалась в {MODEL}", 3)
    if not PY_MLX.exists():
        return refuse("missing", "Нет ~/VG/.venv-mlx", 3)
    from app import img
    hit = img.render_busy(max_age=0.0)
    if hit:
        return refuse("render", f"Сейчас идёт рендер ({hit['app']}, CPU {hit['cpu']}%) — не загружаю модель, чтобы не мешать. Повтори после рендера.")
    m = img.memory()
    if m.get("avail_gb") is not None and m["avail_gb"] < NEED_GB and not force:
        return refuse(
            "memory",
            f"Мало свободной памяти: {m['avail_gb']} ГБ, нужно ≈ {NEED_GB:.0f} ГБ (открыто: {', '.join(m.get('heavy') or ['—'])}). "
            "Закрой Premiere / виртуалку и попробуй снова, либо запусти всё равно (Mac будет свопить).",
        )
    why = free_vg()
    if why:
        return refuse("vg", why)
    time.sleep(2)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    args = [str(PY_MLX), str(SERVE), "--model", str(MODEL), "--port", str(PORT), "--idle-min", str(idle),
            "--state", str(STATE), "--log", str(LOG)] + (["--think"] if think else [])
    if os.environ.get("CLINE_SERVE_MODULE"):          # tests: a fake server instead of mlx_lm.server
        args += ["--python", sys.executable, "--module", os.environ["CLINE_SERVE_MODULE"]]
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=open(LOG, "ab"), stderr=subprocess.STDOUT, start_new_session=True,
                     env=dict(os.environ, PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"))
    say("Запускаю Qwen3.6-27B (MLX 4-bit)… загрузка весов 16 ГБ, обычно 1–3 минуты")
    t0 = time.time()
    while time.time() - t0 < 420:
        if proc.poll() is not None and not state():
            return refuse("failed", f"Сервер упал при запуске — см. {LOG}", 1)
        if healthy():
            try:
                http(f"{BASE}/chat/completions", {"model": "gpt-4o", "max_tokens": 1,
                                                   "messages": [{"role": "user", "content": "hi"}]}, timeout=420)
                break
            except Exception as e:  # noqa: BLE001
                cmd_stop()
                return refuse("failed", f"прогрев: {e}", 1)
        time.sleep(1)
    else:
        cmd_stop()
        return refuse("failed", "Не загрузилась за 7 минут", 1)
    say(f"Готово за {int(time.time() - t0)} с: {BASE}  (модель {PUBLIC_MODEL_ID}, авто-выгрузка после {idle:g} мин простоя)")
    if opn:
        open_cline()
    return 0


def open_cline() -> None:
    for p in ("/Applications/Cline.app", str(HOME / "Applications" / "Cline.app")):
        if os.path.exists(p):
            subprocess.run(["open", p])
            return
    say("Cline.app не найден в /Applications")


def cmd_test() -> int:
    t = time.time()
    r = http(f"{BASE}/chat/completions", {"model": PUBLIC_MODEL_ID, "max_tokens": 120, "temperature": 0.2,
             "messages": [{"role": "user", "content": "Напиши Python-функцию is_palindrome(s). Только код."}]}, timeout=300)
    dt = time.time() - t
    u = r.get("usage") or {}
    say(r["choices"][0]["message"].get("content", "")[:600])
    say(f"--- {dt:.1f} с, usage {u}")
    return 0


def main() -> int:
    c = (sys.argv[1] if len(sys.argv) > 1 else "status")
    if c == "start":
        return cmd_start(sys.argv[2:])
    if c == "stop":
        return cmd_stop()
    if c == "test":
        return cmd_test()
    return cmd_status()


if __name__ == "__main__":
    sys.exit(main())
