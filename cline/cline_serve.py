"""Supervisor for the Cline model server (HIV-15): runs `mlx_lm.server` on an inner port and a tiny
OpenAI-compatible proxy on the public port (47621). The proxy:
  - lists only the local Qwen id (never gpt-4o / cloud names)
  - rewrites any requested model name to the already-loaded weights (never lets mlx_lm fetch from HF)
  - unloads after IDLE minutes without requests
Independent of VG; VG only looks at the state file (app/cline_llm.py) so FLUX / Local AI never load
next to it (ONE heavy model at a time).
Runs under ~/VG/.venv-mlx.  Usage: python cline_serve.py --model DIR --port N [--idle-min 30] [--think] ...
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ids import MLX_MODEL_ID, PUBLIC_MODEL_ID, PUBLIC_MODEL_NAME  # noqa: E402

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length"}


def models_payload() -> bytes:
    now = int(time.time())
    return json.dumps({
        "object": "list",
        "data": [{
            "id": PUBLIC_MODEL_ID,
            "object": "model",
            "created": now,
            "owned_by": "local",
            "name": PUBLIC_MODEL_NAME,
        }],
    }).encode()


def alias_body(body: bytes | None, content_type: str) -> bytes | None:
    """Force any JSON request that names a model to use the already-loaded MLX id."""
    if not body or "json" not in (content_type or "").lower():
        if not body:
            return body
        # still try — Cline sends application/json
    try:
        data = json.loads(body)
    except Exception:  # noqa: BLE001
        return body
    if isinstance(data, dict) and "model" in data:
        data["model"] = MLX_MODEL_ID
        return json.dumps(data).encode()
    return body


def is_models_list(path: str) -> bool:
    p = path.split("?", 1)[0].rstrip("/")
    return p.endswith("/models") or p == "/models"


class Proxy(BaseHTTPRequestHandler):
    inner_port = 0

    def log_message(self, fmt, *a):
        sys.stderr.write("proxy: " + (fmt % a) + "\n")
        sys.stderr.flush()

    def _forward(self):
        if self.command == "GET" and is_models_list(self.path):
            b = models_payload()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        body = alias_body(body, self.headers.get("Content-Type") or "")
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        if body is not None:
            headers["Content-Length"] = str(len(body))
            headers.setdefault("Content-Type", "application/json")
        conn = HTTPConnection("127.0.0.1", self.inner_port, timeout=600)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            self.send_response(resp.status, resp.reason)
            for k, v in resp.getheaders():
                if k.lower() not in HOP:
                    self.send_header(k, v)
            self.end_headers()
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                try:
                    self.wfile.flush()
                except Exception:  # noqa: BLE001
                    break
        except Exception as e:  # noqa: BLE001
            msg = json.dumps({"error": {"message": f"local proxy: {e}", "type": "proxy_error"}}).encode()
            try:
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
            except Exception:  # noqa: BLE001
                pass
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def do_GET(self):  # noqa: N802
        self._forward()

    def do_POST(self):  # noqa: N802
        self._forward()

    def do_PUT(self):  # noqa: N802
        self._forward()

    def do_DELETE(self):  # noqa: N802
        self._forward()

    def do_HEAD(self):  # noqa: N802
        self._forward()


def start_proxy(public_port: int, inner_port: int) -> ThreadingHTTPServer:
    Proxy.inner_port = inner_port
    httpd = ThreadingHTTPServer(("127.0.0.1", public_port), Proxy)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def connections(port: int) -> int:
    """Established clients on the public proxy port (any local pid)."""
    try:
        out = subprocess.run(
            ["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:ESTABLISHED"],
            capture_output=True, text=True, timeout=5,
        ).stdout
        return max(0, len(out.strip().splitlines()) - 1)
    except Exception:  # noqa: BLE001
        return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--port", type=int, default=47621)
    ap.add_argument("--inner-port", type=int, default=0, help="mlx_lm bind; default = public+1")
    ap.add_argument("--idle-min", type=float, default=30.0)
    ap.add_argument("--think", action="store_true", help="leave Qwen thinking ON (slower, more careful)")
    ap.add_argument("--state", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--module", default="mlx_lm.server")
    ap.add_argument("--extra", nargs=argparse.REMAINDER, default=[])
    a = ap.parse_args(argv)
    inner = a.inner_port or (a.port + 1)

    cmd = [a.python] + ([a.module] if a.module.endswith(".py") else ["-m", a.module]) + [
        "--model", a.model, "--host", "127.0.0.1", "--port", str(inner),
        "--max-tokens", "8192", "--prefill-step-size", "512", "--prompt-cache-size", "2",
        "--prompt-cache-bytes", str(3 * 1024 ** 3), "--temp", "0.7", "--top-p", "0.8", "--top-k", "20"]
    if not a.think:
        cmd += ["--chat-template-args", json.dumps({"enable_thinking": False})]
    cmd += a.extra
    lf = open(a.log, "ab")
    # Offline: even if a model id slipped past the proxy, mlx_lm must not hit HuggingFace.
    child = subprocess.Popen(cmd, stdout=lf, stderr=lf, env=dict(os.environ, HF_HUB_OFFLINE="1"))
    state = {"pid": os.getpid(), "child": child.pid, "port": a.port, "inner_port": inner,
             "model": a.model, "model_id": PUBLIC_MODEL_ID, "started": time.time(),
             "think": bool(a.think), "idle_min": a.idle_min}
    tmp = a.state + ".tmp"
    open(tmp, "w").write(json.dumps(state))
    os.replace(tmp, a.state)

    httpd = start_proxy(a.port, inner)

    def bye(*_):
        try:
            httpd.shutdown()
        except Exception:  # noqa: BLE001
            pass
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(20)
            except subprocess.TimeoutExpired:
                child.kill()
        try:
            os.remove(a.state)
        except OSError:
            pass
        sys.exit(0)

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    last = time.time()
    seen_size = 0
    tick = 0
    while child.poll() is None:
        time.sleep(2)
        tick += 1
        try:
            sz = os.path.getsize(a.log)
        except OSError:
            sz = seen_size
        if sz != seen_size:
            seen_size, last = sz, time.time()
        if tick % 5 == 0 and connections(a.port):
            last = time.time()
        if time.time() - last > a.idle_min * 60:
            print(f"idle {a.idle_min} min — unloading", file=sys.stderr, flush=True)
            bye()
    try:
        os.remove(a.state)
    except OSError:
        pass
    try:
        httpd.shutdown()
    except Exception:  # noqa: BLE001
        pass
    return child.returncode or 0


if __name__ == "__main__":
    sys.exit(main())
