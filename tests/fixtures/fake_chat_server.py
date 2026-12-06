"""Stand-in for the Cline proxy / mlx_lm.server for Qwen Chat tests and screenshots: /health, /v1/models and a streaming
/v1/chat/completions that returns `reasoning` deltas when enable_thinking is on. Markers in the last user message:
[[LONGTHINK]] endless reasoning (to hit the budget), [[SLOW]] slow answer (to test Stop), [[FAIL]] HTTP 500."""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWER = ("Конечно! Вот короткий пример на Python:\n\n```python\ndef is_palindrome(s: str) -> bool:\n    s = ''.join(c.lower() for c in s if c.isalnum())\n"
          "    return s == s[::-1]\n```\n\nКак это работает:\n\n1. Убираем всё, кроме букв и цифр.\n2. Сравниваем строку с её **перевёрнутой** копией.\n\n"
          "| Вход | Результат |\n|---|---|\n| `\"Шалаш\"` | `True` |\n| `\"Дом\"` | `False` |\n")


class State:
    requests: list = []


def make(port: int):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _json(self, o, code=200):
            b = json.dumps(o).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/health"):
                return self._json({"status": "ok"})
            return self._json({"object": "list", "data": [{"id": "qwen3.6-27b-local", "object": "model"}]})

        def _chunk(self, delta, finish=None):
            d = json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})
            self.wfile.write(f"data: {d}\n\n".encode()); self.wfile.flush()

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            State.requests.append(body)
            last = next((m["content"] for m in reversed(body["messages"]) if m["role"] == "user"), "")
            sysmsgs = [m["content"] for m in body["messages"] if m["role"] == "system"]
            think = bool((body.get("chat_template_kwargs") or {}).get("enable_thinking"))
            if "[[FAIL]]" in last:
                return self._json({"error": "boom"}, 500)
            self.send_response(200); self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache"); self.send_header("Transfer-Encoding", "chunked") if False else None
            self.send_header("Connection", "close"); self.end_headers()
            try:
                self._chunk({"role": "assistant"})
                if think:
                    if "[[LONGTHINK]]" in last:
                        for i in range(100000):
                            self._chunk({"reasoning": "Думаю дальше, шаг %d. " % i}); time.sleep(0.003)
                    else:
                        for w in "Пользователь просит пример. Нужна короткая функция, проверю на 'Шалаш'. ".split(" "):
                            self._chunk({"reasoning": w + " "}); time.sleep(0.01)
                text = ANSWER
                if len(sysmsgs) > 1:
                    text = "Итог после обрыва раздумий."
                if "[[SLOW]]" in last:
                    text = "слово " * 400
                step = 7 if "[[SLOW]]" not in last else 6
                for i in range(0, len(text), step):
                    self._chunk({"content": text[i:i + step]}); time.sleep(0.004 if "[[SLOW]]" not in last else 0.03)
                self._chunk({}, "stop")
                self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                State.requests.append({"aborted": True})

    s = ThreadingHTTPServer(("127.0.0.1", port), H)
    s.daemon_threads = True
    return s


if __name__ == "__main__":
    srv = make(int(sys.argv[1]))
    srv.serve_forever()
