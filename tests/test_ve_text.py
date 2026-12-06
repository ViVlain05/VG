"""VE «Задача»: transcribe -> chapters (таймкоды) -> summary (выжимка), the rules / routing for them, and the requirement
cards (GigaAM / a language model) with the in-chat install -> auto-run. GigaAM and the LLMs are mocked, installs are
fake (VG_SETUP_FAKE), no network.  Run:  python tests/test_ve_text.py"""
import os, subprocess, sys, time
from pathlib import Path
os.environ.update(VG_SETUP_FAKE="1", VG_SETUP_FAKE_STEP="0.02")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME, VM/VPN forbidden)
from app import cline_llm, codex_cc, grok, local_llm, server, setup  # noqa: E402
from app import ve_actions as A, ve_plan as PL, ve_task as VT, ve_text as X  # noqa: E402

assert setup.FAKE
A.OPEN_DRY = True
VT.WAIT_POLL = 0.1
VT.WATCH_POLL = 0.1
VT.RENDER_BUSY = lambda: None
codex_cc.binary = lambda: None
grok.binary = lambda: None
cline_llm.running = lambda: False
local_llm.downloading = lambda key: False
C = server.create_app().test_client()
W = Path(T.HOME) / "Лекция"
W.mkdir()
WAV = W / "лекция.wav"
subprocess.run([A.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=f=300:d=3", str(WAV)], check=True)

SRT = "".join(f"{i + 1}\n00:{i // 2:02d}:{(i % 2) * 30:02d},000 --> 00:{i // 2:02d}:{(i % 2) * 30 + 5:02d},000\nфраза номер {i} про тему {i // 4}\n\n"
              for i in range(12))
TXT = X.srt_to_lines(SRT)
TR_CALLS = []


def fake_transcriber(ctx, path):
    TR_CALLS.append(path)
    ctx.p(0.5, "Транскрибация (GigaAM)…")
    return {"srt": SRT, "txt": TXT}


A.TRANSCRIBER = fake_transcriber
ASKED = []


def fake_llm(prompt):
    ASKED.append(prompt)
    if "главы" in prompt:
        return "<think>хм</think>1. 00:00:00 — Вступление и тема\n[00:02:00] Вторая тема\n00:02:10 — слишком близко\n5:00 — Итоги"
    return "## Коротко\nЛекция про темы.\n## Главное\n- [00:00:00] первая мысль\n- [00:04:30] вторая мысль"


def wait_task(tid, states=("done", "error", "cancelled"), t=60):
    end = time.time() + t
    x = None
    while time.time() < end:
        x = next((y for y in C.get("/ve/api/tasks").get_json()["tasks"] if y["id"] == tid), None)
        if x and x["state"] in states:
            return x
        time.sleep(0.1)
    raise AssertionError(f"task {tid} timeout: {x and (x['state'], x.get('needs'), x.get('error'))}")


def submit(text, inputs):
    t = C.post("/ve/api/submit", json={"text": text, "inputs": inputs}).get_json()["task"]
    return wait_task(t["id"], ("ready",)) if t["state"] == "planning" else t


def test_rules_and_routing():
    r = PL.rules_plan("оттранскрибируй, сделай таймкоды и выжимку")
    assert [s["action"] for s in r["steps"]] == ["transcribe", "chapters", "summary"] and r["confidence"] == 1, r
    assert [s["action"] for s in PL.rules_plan("выжми суть и напиши таймкоды для ютуба")["steps"]] == ["chapters", "summary"]
    assert [s["action"] for s in PL.rules_plan("вырежи по таймкодам 1:20-3:45")["steps"]] == ["cut"]
    assert [s["action"] for s in PL.rules_plan("сделай субтитры")["steps"]] == ["transcribe"]
    assert VT.wants_task("https://youtu.be/x сделай выжимку", [])
    assert VT.wants_task("https://youtu.be/x выжимка интервью", [])          # podcast words, but it is about the words
    assert VT.wants_task("https://youtu.be/x транскрибируй", [])
    assert not VT.wants_task("https://disk.yandex.ru/d/x подкаст Максима, гость Ельвич, нарежь", [])
    # a link only needed for its words -> sound only; chapters alone still get a transcribe step in front
    p = VT.fix_text_plan([{"action": "download", "params": {"urls": ["https://youtu.be/x"]}}, {"action": "chapters", "params": {}}], [])
    assert [s["action"] for s in p] == ["download", "transcribe", "chapters"] and p[0]["params"]["audio_only"]
    p = VT.fix_text_plan([{"action": "download", "params": {}}, {"action": "convert", "params": {}}, {"action": "transcribe", "params": {}}], [])
    assert not p[0]["params"].get("audio_only")
    assert "transcribe → chapters → summary" in PL.build_prompt("x", [], [])
    print("rules + routing ok")


def test_helpers():
    assert TXT.splitlines()[0] == "[00:00:00] фраза номер 0 про тему 0" and TXT.splitlines()[3] == "[00:01:30] фраза номер 3 про тему 0"
    assert X.srt_to_lines("просто текст") == "просто текст"
    ch = X.parse_chapters(X.clean_answer(fake_llm("главы")))
    assert ch == [(0, "Вступление и тема"), (120, "Вторая тема"), (130, "слишком близко"), (300, "Итоги")], ch
    assert X.merge_chapters(ch) == [(0, "Вступление и тема"), (120, "Вторая тема"), (300, "Итоги")]
    assert len(X.merge_chapters([(i * 60, f"t{i}") for i in range(10)], max_items=4)) == 4
    assert len(X.chunks("\n".join(["x" * 100] * 50), 1000)) == 6
    print("helpers ok")


def test_cards_install_and_autorun():
    t = submit("оттранскрибируй, сделай таймкоды и выжимку", [str(WAV)])
    assert [s["action"] for s in t["plan"]] == ["transcribe", "chapters", "summary"], t["plan"]
    needs = {c["id"]: c for c in t["needs"]}
    assert needs["gm"]["kind"] == "install" and not needs["gm"]["met"] and needs["gm"]["parts"] == ["gm"] and needs["gm"]["bytes"] > 1e9
    llm = needs["llm"]
    assert not llm["met"] and not llm["options"] and llm["downloads"], llm               # nothing usable: offer downloads
    dl = next(d for d in llm["downloads"] if d["parts"][0].startswith("lai:"))
    assert dl["bytes"] > 1e9 and dl["state"] == "idle"
    # Run -> blocked, remembered; the task starts by itself once both are installed
    r = C.post(f"/ve/api/task/{t['id']}/run", json={}).get_json()
    assert r["ok"] is False and r["need"] == "requirements" and "GigaAM" in r["error"] and r["task"]["auto_run"], r
    X.ASKERS[dl["parts"][0].replace("lai:", "local:")] = fake_llm
    assert C.post(f"/ve/api/task/{t['id']}/install", json={"parts": ["gm"]}).get_json()["ok"]
    x = wait_task(t["id"], ("ready",))
    assert C.post(f"/ve/api/task/{t['id']}/install", json={"parts": dl["parts"]}).get_json()["ok"]
    x = wait_task(t["id"], t=30)
    assert x["state"] == "done", (x["state"], x.get("error"), x.get("needs"))
    assert setup.installed("gm") and setup.installed("lai_runtime") and setup.installed(dl["parts"][0])
    names = sorted(Path(p).name for p in x["results"])
    assert names == sorted(["лекция.srt", "лекция.txt", "лекция — таймкоды.txt", "лекция — выжимка.md"]), names
    chap = next(p for p in x["results"] if "таймкоды" in Path(p).name)
    got = Path(chap).read_text(encoding="utf-8")
    assert got == "00:00:00 — Вступление и тема\n00:02:00 — Вторая тема\n00:05:00 — Итоги\n", got
    summ = next(s for s in x["plan"] if s["action"] == "summary")
    assert summ["preview"].startswith("Коротко\n") and "первая мысль" in summ["preview"]
    assert any("[00:01:30] фраза номер 3" in p for p in ASKED)                      # the model got the timecoded transcript
    assert not x["needs"] and TR_CALLS == [WAV] and WAV.stat().st_size > 0
    print("cards + install + auto-run ok")


def test_engine_choice_and_srt_input():
    srt = W / "запись.srt"
    srt.write_text(SRT, encoding="utf-8")
    a, b = [], []
    X.ASKERS.update(codex=lambda p: (a.append(p), fake_llm(p))[1], grok=lambda p: (b.append(p), fake_llm(p))[1])
    X.ENGINES_FAKE = lambda: [{"id": "codex", "label": "Codex", "kind": "cloud", "ready": True, "note": "облако"},
                              {"id": "grok", "label": "Grok", "kind": "cloud", "ready": True, "note": "облако"}]
    try:
        X.PREF_F.unlink(missing_ok=True)
        t = submit(f"сделай таймкоды {srt}", [])
        assert [s["action"] for s in t["plan"]] == ["chapters"], t["plan"]          # a transcript given: no GigaAM step
        c = t["needs"][0]
        assert c["id"] == "llm" and not c["met"] and [o["id"] for o in c["options"]] == ["codex", "grok"]
        assert C.post(f"/ve/api/task/{t['id']}/engine", json={"engine": "nope"}).get_json()["ok"] is False
        r = C.post(f"/ve/api/task/{t['id']}/engine", json={"engine": "grok"}).get_json()
        assert r["ok"] and r["task"]["needs"][0]["met"] and r["task"]["engine_now"] == "grok" and X.pref_engine() == "grok"
        assert C.post(f"/ve/api/task/{t['id']}/run", json={}).get_json()["ok"]
        x = wait_task(t["id"])
        assert x["state"] == "done" and b and not a, (x.get("error"), len(a), len(b))
        assert Path(x["results"][0]).name == "запись — таймкоды.txt"
        t2 = submit(f"выжимка {srt}", [])                                       # the remembered pick is used next time
        assert t2["needs"][0]["met"] and t2["engine_now"] == "grok"
    finally:
        X.ENGINES_FAKE = None
    print("engine choice + srt input ok")


def test_long_transcript_map_reduce():
    long_srt = W / "длинная.srt"
    long_srt.write_text("".join(f"{i + 1}\n{i // 3600:02d}:{i // 60 % 60:02d}:{i % 60:02d},000 --> {i // 3600:02d}:{i // 60 % 60:02d}:{i % 60:02d},900\n"
                                f"{'слово ' * 40}{i}\n\n" for i in range(0, 4000, 4)), encoding="utf-8")
    calls = []
    X.ASKERS["local:test"] = lambda p: (calls.append(p), "## Коротко\nитог" if "конспект длинного" in p else "- [00:00:01] пункт")[1]
    out = Path(T.HOME) / "map_reduce"
    ctx = A.Ctx(outdir=out, reports=[str(long_srt)], engine="local:test")
    X.ENGINES_FAKE = lambda: [{"id": "local:test", "label": "t", "kind": "local", "ready": True}]
    try:
        res = X.a_summary(ctx, [], {"length": "подробно"})
    finally:
        X.ENGINES_FAKE = None
    n_parts = len(X.chunks(X.srt_to_lines(long_srt.read_text(encoding="utf-8")), X.LOCAL_CHUNK))
    assert n_parts > 2 and len(calls) == n_parts + 1, (n_parts, len(calls))
    assert "часть 1 из" in calls[0] and "Подробно" in calls[-1] and res[0].read_text(encoding="utf-8").startswith("# длинная\n\n## Коротко")
    print("map-reduce ok")


def test_no_transcript_error():
    ctx = A.Ctx(outdir=Path(T.HOME) / "nt", engine="codex")
    X.ENGINES_FAKE = lambda: [{"id": "codex", "label": "Codex", "kind": "cloud", "ready": True}]
    try:
        X.a_chapters(ctx, [WAV], {})
        raise AssertionError("must fail")
    except A.StepError as e:
        assert "Транскрибировать" in str(e)
    finally:
        X.ENGINES_FAKE = None
    print("no transcript ok")


if __name__ == "__main__":
    test_rules_and_routing()
    test_helpers()
    test_cards_install_and_autorun()
    test_engine_choice_and_srt_input()
    test_long_transcript_map_reduce()
    test_no_transcript_error()
    print("ALL OK")
