"""Local engine (MLX + gpt-oss): harmony parsing, the tool loop against a mock OpenAI server, ask_user, server
lifecycle (start / idle stop / parent death) with a fake mlx_lm.server.  Never touches the VM, VPN or a real model.
Run:  python tests/test_local.py"""
import json, os, sys, tempfile, threading, time, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="vgloc")
os.environ["HOME"] = HOME
os.environ["VG_NO_AUTODL"] = "1"            # no real model downloads from the auto-parts check
_sup = Path(HOME) / "Library" / "Application Support" / "VG"      # the owner's Mac (Claude Code on), wizard done
_sup.mkdir(parents=True, exist_ok=True)
(_sup / "setup.json").write_text('{"done": true, "owner": true}')
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from flask import Flask  # noqa: E402
from app import cc, local_agent, local_llm, ve_llm, ve_guard  # noqa: E402

cc.AUTO_RUN = False
local_llm.VENV_PY = Path(sys.executable)          # "runtime installed" for the engine list
local_llm.warm = lambda key: None                 # no background model loads from settings changes
local_llm.downloading = lambda key: False         # a real download running on this Mac must not change the results
from app import img as _img  # noqa: E402
_img.VENV_PY = Path("/nonexistent/img-python")   # IMG isn't installed here: the AI group stays CC · LAI (test_img covers IMG)
_img.downloading = lambda: False


def _forbidden(*a, **k):
    raise AssertionError("the local engine must not touch the VM / VPN gate / kill-switch")


for name in ("guest", "guest_ps", "preflight", "gate", "vm_pick", "vm_start", "probe_claude"):
    setattr(ve_llm, name, _forbidden)
ve_guard.hold = _forbidden
ve_guard.trip = _forbidden

app = Flask(__name__)
app.register_blueprint(cc.bp, url_prefix="/cc")
C = app.test_client()

H = lambda ch, body, to=None: (f"<|start|>assistant<|channel|>{ch}" + (f" to=functions.{to} <|constrain|>json" if to else "")
                               + f"<|message|>{body}")


def test_harmony():
    p = local_agent.parse_harmony
    r = p("<|channel|>analysis<|message|>think<|end|><|start|>assistant<|channel|>final<|message|>Привет!")
    assert r["analysis"] == "think" and r["final"] == "Привет!" and not r["call"]
    r = p("<|channel|>analysis<|message|>x<|end|>" + H("commentary", '{"path":"a.txt"}', "read_file"))
    assert r["call"] == ("read_file", '{"path":"a.txt"}')
    r = p("<|channel|>commentary to=functions.bash <|constrain|>json<|message|>{\"command\":\"ls\"}<|call|>")
    assert r["call"][0] == "bash"
    assert p("просто текст")["final"] == "просто текст"
    r = p('analysisнадо файлassistantcommentary to=functions.write_file json{"path":"a"}')    # stripped tokens
    assert r["call"] == ("write_file", '{"path":"a"}') and r["analysis"] == "надо файл"
    assert local_agent.parse_args('```json\n{"a": 1}\n```') == {"a": 1}
    assert local_agent.parse_args('мусор {"a": 2} хвост') == {"a": 2}
    try:
        local_agent.parse_args("{bad")
        raise AssertionError
    except ValueError:
        pass
    print("harmony ok")


class Mock:
    """OpenAI-compatible streaming server replying from a script; records requests."""
    def __init__(self, script):
        self.script, self.requests = list(script), []
        mock = self

        class Hd(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"data":[{"id":"m"}]}')

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                mock.requests.append(body)
                text = mock.script.pop(0) if mock.script else H("final", "конец")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                deltas = []
                if isinstance(text, dict):              # a server that splits reasoning / parses tool calls (Qwen)
                    for k in ("reasoning", "content"):
                        v = text.get(k) or ""
                        deltas += [{k: v[i:i + 7]} for i in range(0, len(v), 7)]
                    for j, tc in enumerate(text.get("tool_calls") or []):
                        a = json.dumps(tc[1], ensure_ascii=False)
                        deltas.append({"tool_calls": [{"index": j, "id": f"c{j}", "type": "function",
                                                       "function": {"name": tc[0], "arguments": a[:5]}}]})
                        deltas.append({"tool_calls": [{"index": j, "function": {"arguments": a[5:]}}]})
                else:
                    deltas = [{"content": text[i:i + 7]} for i in range(0, len(text), 7)]   # split mid-marker on purpose
                for d in deltas:
                    ch = {"choices": [{"index": 0, "delta": d, "finish_reason": None}]}
                    self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
                fin = {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 1000 + 100 * len(mock.requests), "completion_tokens": 50}}
                self.wfile.write(f"data: {json.dumps(fin)}\n\ndata: [DONE]\n\n".encode())
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Hd)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


def _fake_model(key="gpt-oss-20b"):
    d = local_llm.model_dir(key)
    d.mkdir(parents=True, exist_ok=True)
    (d / "config.json").write_text("{}")
    (d / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {"a": "model-1.safetensors"}}))
    (d / "model-1.safetensors").write_bytes(b"x")
    return d


def _new_local_chat(text, cwd):
    C.post("/cc/api/settings", json={"engine": "local", "effort": "high"})
    r = C.post("/cc/api/send", json={"text": text, "cwd": cwd}).get_json()
    assert r["ok"], r
    return r["chat"]


def test_tool_loop():
    _fake_model()
    st = C.get("/cc/api/state").get_json()
    assert st["local"]["models"][0]["installed"] and st["settings"]["engine"] == "claude"
    eng = [e for e in st["engines"] if e["tab"] in ("CC", "LAI")]            # + Codex/Grok when installed on this Mac
    assert [e["tab"] for e in eng] == ["CC", "LAI"] and all(e["ready"] for e in eng)
    work = Path(tempfile.mkdtemp(prefix="vgwork"))
    todos = [{"content": "Создать файл", "activeForm": "Создаёт файл", "status": "in_progress"},
             {"content": "Проверить", "activeForm": "Проверяет", "status": "pending"}]
    m = Mock([
        "<|channel|>analysis<|message|>план<|end|>" + H("commentary", json.dumps({"todos": todos}), "todo_write"),
        H("commentary", json.dumps({"path": "hello.txt", "content": "привет\n"}), "write_file"),
        H("commentary", '{"path": broken', "list_dir"),                       # malformed -> nudge
        H("commentary", "{}", "list_dir"),
        H("commentary", json.dumps({"command": "cat hello.txt"}), "bash"),
        "<|channel|>analysis<|message|>готово<|end|>" + H("final", "Создал hello.txt."),
    ])
    c = _new_local_chat("создай файл", str(work))
    assert c["engine"] == "local" and c["model"] == "gpt-oss-20b" and c["effort"] == "high" and not c["ultra"]
    out = local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    assert out == "Создал hello.txt." and (work / "hello.txt").read_text() == "привет\n"
    s = cc.load()
    ch = cc._chat(s, c["id"])
    assert ch["status"] == "done" and ch["run"]["pct"] == 100.0 and len(ch["run"]["todos"]) == 2, ch
    assert ch["run"]["ctx"]["window"] == 32768 and ch["run"]["ctx"]["used"] == 1650, ch["run"]["ctx"]
    assert cc.messages(c["id"])[-1]["text"] == "Создал hello.txt."
    req = m.requests
    assert len(req) == 6 and all(r["chat_template_kwargs"]["reasoning_effort"] == "high" for r in req)
    assert req[0]["max_tokens"] == 8192 and {t["function"]["name"] for t in req[0]["tools"]} >= {"bash", "ask_user"}
    last = req[-1]["messages"]
    assert last[0]["role"] == "system" and str(work) in last[0]["content"]
    tool_msgs = [x for x in last if x["role"] == "tool"]
    assert [x["name"] for x in tool_msgs] == ["todo_write", "write_file", "list_dir", "bash"]
    assert "hello.txt" in tool_msgs[2]["content"] and "привет" in tool_msgs[3]["content"]
    asst = [x for x in last if x["role"] == "assistant"]
    assert all(isinstance(a["tool_calls"][0]["function"]["arguments"], dict) for a in asst)
    assert all("<|channel|>" not in json.dumps(a, ensure_ascii=False) for a in asst)
    assert any("не разобран" in (x.get("content") or "") for x in last if x["role"] == "user")
    tr = local_agent.load_transcript(c["id"])
    assert tr[-1] == {"role": "assistant", "content": "Создал hello.txt."}      # no thinking on finals
    # second turn continues the same history
    m.script = [H("final", "Да, помню.")]
    C.post("/cc/api/send", json={"text": "помнишь?", "chat": c["id"]})
    assert cc._chat(cc.load(), c["id"])["status_text"] == cc.WAITING_LOCAL
    local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    assert m.requests[-1]["messages"][1]["content"] == "создай файл" and cc.messages(c["id"])[-1]["text"] == "Да, помню."
    print("tool loop ok")
    return c, m


def test_ask_user(c, m):
    qs = {"questions": [{"question": "Какой формат?", "header": "Формат",
                         "options": [{"label": "MP4", "description": ""}, {"label": "MOV", "description": ""}]}]}
    m.script = [H("commentary", json.dumps(qs), "ask_user")]
    C.post("/cc/api/send", json={"text": "сделай экспорт", "chat": c["id"]})
    local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    ch = cc._chat(cc.load(), c["id"])
    assert ch["status"] == "question" and ch["question"]["questions"][0]["question"] == "Какой формат?"
    r = C.post(f"/cc/api/chat/{c['id']}/answer", json={"answers": ["MOV"]}).get_json()
    assert r["ok"]
    m.script = [H("final", "Экспорт в MOV.")]
    local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    msgs = m.requests[-1]["messages"]
    assert msgs[-1]["role"] == "tool" and msgs[-1]["name"] == "ask_user" and "MOV" in msgs[-1]["content"]
    assert cc._chat(cc.load(), c["id"])["status"] == "done"
    print("ask_user ok")


def test_bad_calls_give_up():
    work = tempfile.mkdtemp(prefix="vgwork")
    m = Mock([H("commentary", "{x", "nope")] * 3)
    c = _new_local_chat("x", work)
    try:
        local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
        raise AssertionError("should give up")
    except RuntimeError as e:
        assert "3 раза" in str(e)
    print("bad calls ok")


def test_settings_engine():
    s = C.post("/cc/api/settings", json={"engine": "claude", "model": "claude-opus-4-6"}).get_json()
    assert s["settings"]["engine"] == "claude" and s["settings"]["model"] == "claude-opus-4-6"
    s = C.post("/cc/api/settings", json={"engine": "local", "model": "claude-sonnet-5-5", "effort": "max", "ultra": True}).get_json()
    st = s["settings"]
    assert st["engine"] == "local" and st["model"] == "claude-opus-4-6" and st["effort"] != "max" and not st["ultra"]
    s = C.post("/cc/api/settings", json={"effort": "low"}).get_json()
    assert s["settings"]["local_effort"] == "low" and s["settings"]["effort"] != "low"
    # a Claude chat stays Claude even when the setting is local
    C.post("/cc/api/settings", json={"engine": "claude"})
    r = C.post("/cc/api/send", json={"text": "claude chat"}).get_json()
    assert r["chat"]["engine"] == "claude" and r["chat"]["status_text"] == cc.WAITING
    C.post("/cc/api/settings", json={"engine": "local"})
    s = C.post("/cc/api/settings", json={"chat": r["chat"]["id"], "model": "claude-opus-5-5", "effort": "max"}).get_json()
    cl = next(x for x in s["chats"] if x["id"] == r["chat"]["id"])
    assert cl["model"] == "claude-opus-5-5" and cl["effort"] == "max"
    # no model on disk -> a local chat is refused
    import shutil
    shutil.rmtree(local_llm.model_dir("gpt-oss-20b"))
    r = C.post("/cc/api/send", json={"text": "x"}).get_json()
    assert not r["ok"] and "не скачана" in r["error"]
    e = [x for x in C.get("/cc/api/state").get_json()["engines"] if x["tab"] in ("CC", "LAI")]   # model missing: not ready
    assert [x["tab"] for x in e] == ["CC", "LAI"] and not e[1]["ready"]
    vp = local_llm.VENV_PY
    local_llm.VENV_PY = Path("/nonexistent/python")
    assert "LAI" not in [x["tab"] for x in C.get("/cc/api/state").get_json()["engines"]]   # no runtime: no LAI
    local_llm.VENV_PY = vp
    _fake_model()
    print("settings ok")


FAKE_SERVER = '''
import sys, json
from http.server import BaseHTTPRequestHandler, HTTPServer
a = sys.argv
port = int(a[a.index("--port") + 1])
assert a[a.index("--host") + 1] == "127.0.0.1"
class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 500); self.end_headers(); self.wfile.write(b'{"status":"ok"}')
    def do_POST(self):
        n = int(self.headers["Content-Length"]); body = json.loads(self.rfile.read(n))
        assert body["max_tokens"] == 1
        time.sleep(0.3)                     # "loading the weights"
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"choices":[]}')
import time; time.sleep(0.5)
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def _alive(pid):
    try:
        os.kill(pid, 0)
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
        return bool(out.strip()) and "Z" not in out
    except OSError:
        return False


def test_lifecycle():
    fake = Path(tempfile.mkdtemp(prefix="fakemlx"))
    (fake / "mlx_lm").mkdir()
    (fake / "mlx_lm" / "__init__.py").write_text("")
    (fake / "mlx_lm" / "server.py").write_text(FAKE_SERVER)
    os.environ["PYTHONPATH"] = str(fake)
    local_llm.VENV_PY = Path(sys.executable)
    _fake_model()
    states = []
    url = local_llm.ensure("gpt-oss-20b", on_state=states.append)
    st = local_llm.status()
    assert st["state"] == "ready" and url.startswith("http://127.0.0.1:") and states == ["starting"] and st["load_s"] >= 0.7
    pid = local_llm._srv["proc"].pid
    assert local_llm.PIDFILE.exists() and local_llm.rss_mb() > 0
    assert local_llm.ensure("gpt-oss-20b") == url                     # reused, not restarted
    # idle stop
    local_llm.IDLE_S = 1.0
    with local_llm.use():
        time.sleep(6.5)
        assert local_llm.status()["state"] == "ready"                 # in use: never reaped
    t0 = time.time()
    while local_llm.status()["state"] != "stopped" and time.time() - t0 < 15:
        time.sleep(0.5)
    assert local_llm.status()["state"] == "stopped" and not _alive(pid) and not local_llm.PIDFILE.exists()
    # stop() on quit
    local_llm.ensure("gpt-oss-20b")
    pid = local_llm._srv["proc"].pid
    local_llm.shutdown()
    assert not _alive(pid) and local_llm.status()["state"] == "stopped"
    # parent death: the wrapper takes the server down by itself
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"])
    port = local_llm._free_port()
    w = subprocess.Popen([sys.executable, str(ROOT / "app" / "mlx_serve.py"), str(parent.pid), "--model", "x",
                          "--host", "127.0.0.1", "--port", str(port)])
    time.sleep(1.2)
    assert local_llm._get(f"http://127.0.0.1:{port}/health") is not None
    parent.wait()
    w.wait(10)
    time.sleep(0.5)
    assert local_llm._get(f"http://127.0.0.1:{port}/health") is None
    # switching models while one is still loading: the superseded load must not clobber the new server's state,
    # and only ONE server may stay alive
    _fake_model("qwen3.6-35b-a3b")
    errs = []
    def first():
        try:
            local_llm.ensure("gpt-oss-20b")
        except RuntimeError as e:
            errs.append(str(e))
    t1 = threading.Thread(target=first); t1.start()
    time.sleep(0.2)
    url2 = local_llm.ensure("qwen3.6-35b-a3b")
    t1.join(20)
    st = local_llm.status()
    assert st["state"] == "ready" and st["model"] == "qwen3.6-35b-a3b" and errs and "другая модель" in errs[0], (st, errs)
    me = f"mlx_serve.py {os.getpid()} "
    alive = subprocess.run(["pgrep", "-f", me], capture_output=True, text=True).stdout.split()
    assert len(alive) == 1 and int(alive[0]) == local_llm._srv["proc"].pid, alive
    # a stray server (lost reference) is still taken down by stop()
    stray = subprocess.Popen([sys.executable, str(ROOT / "app" / "mlx_serve.py"), str(os.getpid()), "--model", "x",
                              "--host", "127.0.0.1", "--port", str(local_llm._free_port())], start_new_session=True)
    time.sleep(0.5)
    local_llm.stop()
    stray.wait(10)
    assert not subprocess.run(["pgrep", "-f", me], capture_output=True, text=True).stdout.strip()
    print("lifecycle ok")


if __name__ == "__main__":
    test_harmony()
    c, m = test_tool_loop()
    test_ask_user(c, m)
    test_bad_calls_give_up()
    test_settings_engine()
    test_lifecycle()
    print("all ok")
