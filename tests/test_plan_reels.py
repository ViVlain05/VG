"""Step plans from the phrase + reels by timecodes.
Run:  python tests/test_plan_reels.py   (no network, no Codex; uses tests/fixtures/reels and any real
~/Downloads/Тест/* projects that already have a sync)."""
import json, sys, tempfile, xml.etree.ElementTree as ET
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import ve_reels  # noqa: E402
from app.ve_parse import parse_heuristic  # noqa: E402

L = " https://disk.yandex.ru/d/abc "


def kinds(text):
    return [s["id"] for s in parse_heuristic(text)["plan"]]


def test_plans():
    assert kinds("подкаст Максима, гость Михаил Ельвич" + L) == ["download", "sync", "cut"]
    assert kinds("подкаст Максима без нарезки" + L) == ["download", "sync"]
    assert kinds("только скачай и синхронизируй" + L) == ["download", "sync"]
    assert kinds("нарезка не нужна, подкаст Димы" + L) == ["download", "sync"]
    assert kinds("только скачай" + L) == ["download"]
    assert kinds("просто скачай исходники" + L) == ["download"]
    p = parse_heuristic("подкаст Димы без транскрибации, без нарезки" + L)["plan"]
    assert [s["label"] for s in p] == ["Загрузка", "Синхронизация"], p
    p = parse_heuristic("подкаст Максима, гость Олег" + L)["plan"]
    assert p[1]["label"] == "Синхронизация и транскрибация" and p[1]["transcribe"] is True
    # reels instead of the cut
    r = parse_heuristic("подкаст Максима" + L + "вместо нарезки нарежь рилсы по таймкодам 12:30-13:45, 1:02:10 – 1:03:00")
    assert [s["id"] for s in r["plan"]] == ["download", "sync", "reels"], r["plan"]
    reels = r["plan"][2]
    assert reels["label"] == "Рилсы" and reels["ranges"] == [[750.0, 825.0], [3730.0, 3780.0]] and reels["ref"] == "source"
    assert r["client"] == "Максим" and r["instructions"] == ""
    # voice quirks, «с … по …», one per line, explicit sync time
    r = parse_heuristic("подкаст максима" + L + "релсы с 2:00 по 2:30\n5:10—5:40\n01:00:05-01:00:50 по синхрону")
    st = r["plan"][-1]
    assert st["kind"] == "reels" and st["ranges"] == [[120.0, 150.0], [310.0, 340.0], [3605.0, 3650.0]] and st["ref"] == "sync", st
    assert kinds("нарежь reels: 10:00 - 10:30" + L) == ["download", "sync", "reels"]
    # two global tasks -> two stages; small wishes stay in the cut prompt
    r = parse_heuristic("подкаст Максима, гость Олег, смонтируй подкаст и нарежь reels 10:00-10:30; убери паузы" + L)
    assert [s["id"] for s in r["plan"]] == ["download", "sync", "reels", "cut"], r["plan"]
    assert r["instructions"] == "убери паузы" and r["guest"] == "Олег", r
    r = parse_heuristic("подкаст Максима, убери паузы и сделай тизер" + L)
    assert [s["id"] for s in r["plan"]] == ["download", "sync", "cut"] and r["instructions"] == "убери паузы и сделай тизер"
    # reels mentioned without timecodes = a wish for the AI cut, not a stage
    assert kinds("подкаст Максима, сделай пару рилсов" + L) == ["download", "sync", "cut"]
    print("plans ok")


def test_timecodes():
    f = ve_reels.find_ranges
    assert [(a, b) for a, b, _ in f("12:30-13:45, 1:02:10-1:03:00")] == [(750, 825), (3730, 3780)]
    assert [(a, b) for a, b, _ in f("с 0:05 по 0:20; от 1:00 до 1:30")] == [(5, 20), (60, 90)]
    assert [(a, b) for a, b, _ in f("12.30 – 13.10")] == [(750, 790)]
    assert f("13:45-12:30") == [] and f("12:75-13:00") == []
    assert ve_reels.tc_seconds("1:02:10") == 3730 and ve_reels.fmt_tc(3730) == "1:02:10"
    print("timecodes ok")


def check_reels(sync_xml: Path, report: dict, label: str):
    cam = ve_reels.primary_camera(report)
    assert cam, "no camera"
    c0 = cam[0]
    a0 = 5.0
    ranges = [(a0, a0 + 6.0), (a0 + 20.0, a0 + 24.5)]
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "r.xml"
        info = ve_reels.build_reels_xml(sync_xml, report, ranges, out, f"{label} — рилсы")
        root = ET.parse(out).getroot()
    seq = root.find("sequence")
    tb = int(seq.find("rate/timebase").text)
    fps = info["fps"]
    gap = round(ve_reels.GAP_SEC * fps)
    lens = [round((b - a) * (1 + c0.get("drift_ppm", 0) * 1e-6) * fps) for a, b in ranges]
    total = int(seq.find("duration").text)
    assert abs(total - (sum(lens) + gap)) <= 2, (total, lens)
    windows = [(0, lens[0]), (lens[0] + gap, lens[0] + gap + lens[1])]
    clips = list(root.iter("clipitem"))
    ids = {c.get("id") for c in clips}
    assert clips and len(ids) == len(clips)
    full = {}
    for c in clips:
        st, en, i, o = (int(c.find(t).text) for t in ("start", "end", "in", "out"))
        assert en - st == o - i and i >= 0, c.get("id")
        assert any(ws <= st and en <= we + 1 for ws, we in windows), (st, en, windows)
        for lk in c.findall("link"):
            assert lk.findtext("linkclipref") in ids
        f = c.find("file")
        if len(f):
            assert f.get("id") not in full, "file defined twice"
            full[f.get("id")] = f
    refs = {c.find("file").get("id") for c in clips}
    assert refs <= set(full), "file used without a definition"
    # every track that has media under a reel also has it in the reels sequence
    tracks = seq.findall("media/video/track") + seq.findall("media/audio/track")
    assert all(t.find("clipitem") is not None for t in tracks if t.find("clipitem") is not None)
    # timecodes are file time of the main camera: its first video clip starts at in = 5 s of that file
    v1 = seq.find("media/video/track")
    first = sorted(v1.findall("clipitem"), key=lambda c: int(c.find("start").text))[0]
    assert first.findtext("name") == Path(c0["file"]).name
    assert abs(int(first.find("in").text) - round(a0 * fps)) <= 1, (first.find("in").text, a0 * fps)
    # the mic (audio-only device) sits at the matching place of its own file
    mic = [f for f in report["files"] if f["kind"] == "audio"]
    if mic:
        m = mic[0]
        seq_t = c0["start_sec"] + a0
        want = (seq_t - m["start_sec"]) / (1 + m.get("drift_ppm", 0) * 1e-6)
        got = [c for c in clips if c.findtext("name") == Path(m["file"]).name and int(c.find("start").text) == 0]
        assert got and abs(int(got[0].find("in").text) - want * fps) <= 2, (got and got[0].find("in").text, want * fps)
    markers = seq.findall("marker")
    assert [int(m.find("in").text) for m in markers] == [0, lens[0] + gap]
    print(f"reels ok: {label} — {info['reels']} рилса, {info['pieces']} кусков, {len(tracks)} дорожек, {tb} fps")


def test_reels():
    fx = ROOT / "tests" / "fixtures" / "reels"
    check_reels(fx / "sync.xml", json.loads((fx / "sync.json").read_text()), "fixture")
    for d in sorted((Path.home() / "Downloads" / "Тест").glob("*")):
        sj = d / ".vg" / "sync.json"
        xs = list(d.glob("*синхрон.xml"))
        if sj.exists() and xs:
            check_reels(xs[0], json.loads(sj.read_text()), d.name)


if __name__ == "__main__":
    test_plans()
    test_timecodes()
    test_reels()
    print("all ok")
