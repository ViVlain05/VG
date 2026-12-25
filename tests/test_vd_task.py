"""VD task line: Russian range parser (words, spoken forms, mm:ss / hh:mm:ss, first/last/after/to-the-end, ambiguity),
the /vd/api/task route, and the LLM fallback rule (only an already-loaded local model, never started for this).
Run:  python tests/test_vd_task.py"""
import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
os.environ["HOME"] = tempfile.mkdtemp(prefix="vgvdtask")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from flask import Flask  # noqa: E402
from app import local_llm, vd, vd_task  # noqa: E402
from app.vd_task import parse  # noqa: E402

D = 312.0
CASES = [   # text, start, end, ambiguous
    ("скачай всё после 21 секунды", 21, D, False),
    ("скачай всё после двадцать первой секунды", 21, D, False),
    ("обрежь с 1:10 по 2:35", 70, 155, False),
    ("первые 30 секунд", 0, 30, False),
    ("первые тридцать секунд", 0, 30, False),
    ("последнюю минуту", D - 60, D, False),
    ("последние 45 секунд", D - 45, D, False),
    ("последние полминуты", D - 30, D, False),
    ("с 21 секунды до конца", 21, D, False),
    ("с двадцати одной секунды до конца", 21, D, False),
    ("первые полторы минуты", 0, 90, False),
    ("с минуты двадцать до двух минут", 80, 120, False),
    ("с одной минуты десяти секунд по две минуты тридцать пять секунд", 70, 155, False),
    ("с 1 минуты 10 секунд до 2 минут 35 секунд", 70, 155, False),
    ("от 0:05 до 0:15", 5, 15, False),
    ("1:10-2:35", 70, 155, False),
    ("1:10 – 2:35", 70, 155, False),
    ("с 10 до 20 секунд", 10, 20, False),
    ("до 40 секунд", 0, 40, False),
    ("30 секунд начиная с минуты", 60, 90, False),
    ("с двух минут", 120, D, False),
    ("скачай кусок с 5 сек по 1 мин", 5, 60, False),
    ("с 2,5 минут до 3 минут", 150, 180, False),
    ("ПЕРВЫЕ 30 СЕКУНД", 0, 30, False),
    # ambiguous -> shown for confirmation
    ("с 10 до 20", 10, 20, True),                      # no units
    ("полторы минуты", 90, D, True),                    # one time, no «с/до»
    ("с 4:00 по 9:00", 240, D, True),                   # end past the video -> clamped
    ("с 2:00 по 1:00", 60, 120, True),                  # swapped
]


def test_parser():
    bad = []
    for text, a, b, amb in CASES:
        r = parse(text, D)
        if not (r.get("ok") and abs(r["start"] - a) < 0.01 and abs(r["end"] - b) < 0.01 and r["ambiguous"] == amb):
            bad.append((text, (a, b, amb), r))
    assert not bad, "\n".join(map(str, bad))
    r = parse("с 1:00:05 по 1:00:20", 4000)
    assert r["ok"] and (r["start"], r["end"]) == (3605, 3620), r
    assert parse("с 0:21 до конца", D)["understood"].startswith("с 0:21 до конца (5:12)")
    print("parser ok:", len(CASES) + 1, "phrases")


def test_errors():
    for text in ("абракадабра", "скачай в хорошем качестве", ""):
        assert not parse(text, D)["ok"], text
    assert not parse("с 10 минут", D)["ok"]                         # starts after the end
    r = parse("последнюю минуту", None)
    assert not r["ok"] and "длину" in r["error"]                    # can't count from the end without a duration
    r = parse("после 21 секунды", None)
    assert r["ok"] and r["start"] == 21 and r["end"] is None       # to the end, duration unknown
    print("errors ok")


def test_llm_fallback_only_when_loaded():
    calls = []
    orig = local_llm.status
    try:
        local_llm.status = lambda: {"state": "stopped", "port": None, "url": None}
        local_llm.ensure = lambda *a, **k: calls.append("ensure") or (_ for _ in ()).throw(AssertionError("must not load a model"))
        r = vd_task.parse_task("кусочек где он смеётся", D)
        assert not r["ok"] and not calls

        class Hd(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(body["messages"][0]["content"])
                out = json.dumps({"choices": [{"message": {"content": 'вот: {"start": 12, "end": 40}'}}]}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Hd)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        local_llm.status = lambda: {"state": "ready", "model": "qwen", "url": f"http://127.0.0.1:{srv.server_port}"}
        r = vd_task.parse_task("кусочек где он смеётся", D)
        assert r["ok"] and r["source"] == "llm" and (r["start"], r["end"]) == (12, 40) and r["ambiguous"], r
        assert "кусочек где он смеётся" in calls[-1]
        r = vd_task.parse_task("первые 30 секунд", D)              # rules win: the model isn't asked
        assert r["source"] == "rules" and len(calls) == 1
        srv.shutdown()
    finally:
        local_llm.status = orig
    print("llm fallback ok")


OPTS = [{"key": "v720", "label": "720p", "kind": "video"}, {"key": "v480", "label": "480p", "kind": "video"},
        {"key": "v360", "label": "360p", "kind": "video"}, {"key": "audio", "label": "Только звук", "kind": "audio"}]
INTENTS = [  # text, quality, rest (what goes to the time parser)
    ("скачай из всех только аудио", "audio", ""),
    ("из всех только звук", "audio", ""),
    ("скачай из всех этих видосов максимальное качество", "max", ""),
    ("из всех лучшее качество", "max", ""),
    ("из всех 1080", 1080, ""),
    ("все в 720p", 720, ""),
    ("в 4к", 2160, ""),
    ("фулл hd", 1080, ""),
    ("из всех первые 30 секунд", None, "первые 30 секунд"),
    ("1080p с 1:10 по 2:35", 1080, "с 1:10 по 2:35"),
    ("только звук последние 45 секунд", "audio", "последние 45 секунд"),
    ("с 360 секунд", None, "с 360 секунд"),          # a number with a unit is time, not a resolution
    ("скачай всё после 21 секунды", None, "скачай все после 21 секунды"),
]


def test_intent_pick_split():
    for text, q, rest in INTENTS:
        it = vd_task.intent(text)
        assert it["quality"] == q and it["rest"] == rest, (text, it)
    pk = vd_task.pick
    assert pk(OPTS, "max")["key"] == "v720" and pk(OPTS, "audio")["key"] == "audio"
    assert pk(OPTS, 480) == {"key": "v480", "label": "480p", "note": ""}
    assert pk(OPTS, 1080)["key"] == "v720" and "ниже" in pk(OPTS, 1080)["note"]         # nearest lower, marked
    assert pk(OPTS, 600)["key"] == "v480" and pk(OPTS, 144)["key"] == "v360" and pk(OPTS, 144)["note"]
    assert pk([{"key": "best", "label": "Лучшее", "kind": "video"}], "max")["key"] == "best"
    assert pk(OPTS, None) is None
    sp = vd_task.split_input("https://youtu.be/a https://www.tiktok.com/@x/video/1, www.instagram.com/reel/z/ из всех аудио https://youtu.be/a")
    assert sp["links"] == ["https://youtu.be/a", "https://www.tiktok.com/@x/video/1", "https://www.instagram.com/reel/z/"] and sp["task"] == "из всех аудио", sp
    p = vd_task.plan("из всех первые 30 секунд", 300, OPTS)
    assert p["ok"] and p["quality"] is None and p["pick"] is None and (p["trim"]["start"], p["trim"]["end"]) == (0, 30)
    p = vd_task.plan("скачай всё", 300, OPTS)
    assert not p["ok"] and p["error"] == "Не понял задачу"
    # covers (Dima, 2026-12-25): «скачать обложки» used to answer «Не нашёл в задаче времени»
    for t in ("скачать обложки", "скачай обложку", "скачай мне обложки этих видео", "из всех только превью", "Обложка", "сохрани превьюшки"):
        p = vd_task.plan(t, 300, OPTS)
        assert p["ok"] and p["cover"] and not p["video"] and p["pick"] is None and p["trim"] is None, (t, p)
    for t in ("скачай обложку и видео в 1080", "видео 1080 с обложкой"):
        p = vd_task.plan(t, 300, OPTS)
        assert p["ok"] and p["cover"] and p["video"] and p["pick"]["key"] == "v720" and p["trim"] is None, (t, p)
    p = vd_task.plan("скачай видео и обложку", 300, OPTS)
    assert p["ok"] and p["cover"] and p["video"] and p["quality"] is None, p
    p = vd_task.plan("обложку и видео, первые 30 секунд", 300, OPTS)
    assert p["ok"] and p["cover"] and p["trim"]["end"] == 30, p
    assert not vd_task.plan("из всех 1080", 300, OPTS)["cover"]
    print("intent/pick/split ok")


def test_route():
    app = Flask(__name__)
    app.register_blueprint(vd.bp, url_prefix="/vd")
    C = app.test_client()
    vd.INFOS["tok1"] = {"duration": 300}
    r = C.post("/vd/api/task", json={"token": "tok1", "text": "последнюю минуту"}).get_json()
    assert r["ok"] and (r["start"], r["end"]) == (240, 300), r
    r = C.post("/vd/api/task", json={"token": "tok1", "text": "ничего"}).get_json()
    assert not r["ok"] and r["error"]
    assert C.post("/vd/api/task", json={"token": "tok1", "text": ""}).status_code == 400
    vd.INFOS["tok2"] = {"duration": 300, "options": {o["key"]: o for o in OPTS}}
    r = C.post("/vd/api/task", json={"token": "tok2", "text": "из всех 1080 первые 30 секунд"}).get_json()
    assert r["ok"] and r["quality"] == 1080 and r["pick"]["key"] == "v720" and "нет 1080p" in r["pick"]["note"], r
    assert (r["trim"]["start"], r["trim"]["end"], r["start"], r["end"]) == (0, 30, 0, 30), r
    r = C.post("/vd/api/task", json={"token": "tok2", "text": "только аудио"}).get_json()
    assert r["ok"] and r["pick"]["key"] == "audio" and r["trim"] is None, r
    r = C.post("/vd/api/split", json={"text": "https://youtu.be/a\nhttps://youtu.be/b из всех максимальное качество"}).get_json()
    assert r["links"] == ["https://youtu.be/a", "https://youtu.be/b"] and r["quality"] == "max" and r["all"], r
    r = C.post("/vd/api/split", json={"text": "https://youtu.be/a"}).get_json()
    assert r["links"] == ["https://youtu.be/a"] and r["task"] == "" and r["quality"] is None, r
    assert "_fix_pinterest" in Path(vd.__file__).read_text()
    print("route ok")


if __name__ == "__main__":
    test_parser()
    test_errors()
    test_llm_fallback_only_when_loaded()
    test_intent_pick_split()
    test_route()
    print("all ok")
