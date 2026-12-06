"""Stand-in for engines/gm_worker.py (GigaAM): POST /api/transcribe {path} -> job; GET /api/job/<id> -> text. Args: --port N --data DIR"""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

port = int(sys.argv[sys.argv.index("--port") + 1])
jobs = {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _j(self, o, code=200):
        b = json.dumps(o).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/api/job/"):
            j = jobs.get(self.path.rsplit("/", 1)[1])
            return self._j({"ok": True, "job": j}) if j else self._j({"ok": False}, 404)
        return self._j({"model_ready": True, "job": None})

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        jid = "j%d" % (len(jobs) + 1)
        jobs[jid] = {"id": jid, "status": "done", "text": "[00:00 -> 00:03] привет это тест голоса", "path": body.get("path")}
        self._j({"ok": True, "job_id": jid})


HTTPServer(("127.0.0.1", port), H).serve_forever()
