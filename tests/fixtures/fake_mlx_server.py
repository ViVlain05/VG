"""Stand-in for mlx_lm.server (HIV-15 tests): /health + /v1/chat/completions on --port; logs a line per request to stderr."""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
print("fake args:", sys.argv[1:], file=sys.stderr, flush=True)


class H(BaseHTTPRequestHandler):
    def _send(self, o):
        b = json.dumps(o).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        self._send({"status": "ok"})

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        self._send({"choices": [{"message": {"role": "assistant", "content": "def is_palindrome(s): return s == s[::-1]"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 9}, "model": body.get("model")})

    def log_message(self, fmt, *a):
        print('127.0.0.1 - - "%s"' % (fmt % a), file=sys.stderr, flush=True)


HTTPServer(("127.0.0.1", port), H).serve_forever()
