"""Links to files in answers (md.js -> /cc/api/file -> VG's viewer), the board's colour before it loads, the open chat's dot.
Run:  python tests/test_links.py"""
import json, re, shutil, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME)
from app import cc  # noqa: E402
C, ST = T.C, Path(cc.__file__).with_name("static")


def test_find():
    d = Path.home() / "Учёба"
    (d / "итоги").mkdir(parents=True)
    f, g = d / "ИББ_итоги_ответы.md", d / "итоги" / "план (1).md"
    f.write_text("ответ", encoding="utf-8")
    g.write_text("x", encoding="utf-8")
    s = cc.load()
    for i, w in (("k1", str(d)), ("k2", r"C:\Users\u\X"), ("k3", r"\\Mac\Home\Учёба")):
        s["chats"].append({"id": i, "title": i, "engine": "claude", "cwd": w, "status": "done", "created": time.time(), "updated": time.time()})
    cc.save(s)

    def ask(chat, p):
        return C.get("/cc/api/file", query_string={"chat": chat, "path": p}).get_json()
    r = ask("k1", f.name)
    assert r["ok"] and r["name"] == f.name and r["size"] == f.stat().st_size and Path(r["p"]) == f.resolve(), r
    for p in (str(f), f"{f.name}:12", f"{f.name}#L3", f"file://{f}", "~/Учёба/" + f.name, "итоги/план%20(1).md", "итоги/план (1).md"):
        assert ask("k1", p)["ok"], p
    assert ask("k3", f.name)["ok"]                                          # the VM's name for a Mac folder
    assert "виртуалки" in ask("k2", "a.md")["error"]                        # the VM's own disk
    for p in ("нет.md", "", "/etc/passwd", "итоги"):                        # missing, outside the user's folders, a folder
        assert not ask("k1", p)["ok"], p
    print("find ok")


def md(texts):
    js = ("global.window={};global.document={addEventListener(){}};require(process.argv[1]);"
          "console.log(JSON.stringify(JSON.parse(process.argv[2]).map(window.VG.md)))")
    r = subprocess.run(["node", "-e", js, str(ST / "md.js"), json.dumps(texts)], capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_md():
    if not shutil.which("node"):
        return print("md: no node, skipped")
    a, b, c, d, e, f = md(["в [ИББ_итоги_ответы.md](ИББ_итоги_ответы.md), и", "[`a.py`](src/a.py:12) [x](план (1).md)",
                           "[я](javascript:alert(1).md) f[i](x)", '[q](a"onclick=1.md)', "ИББ_итоги_ответы и _курсив_", "[`s`](https://ya.ru)"])
    assert 'data-f="ИББ_итоги_ответы.md"' in a and ">ИББ_итоги_ответы.md</a>, и" in a and "<em>" not in a, a
    assert 'data-f="src/a.py:12"' in b and "<code>a.py</code></a>" in b and 'data-f="план (1).md"' in b, b
    assert "<a" not in c, c                                                 # another scheme, plain code: as it was
    assert 'data-f="a&quot;onclick=1.md"' in d, d
    assert "ИББ_итоги_ответы и <em>курсив</em>" in e, e
    assert 'href="https://ya.ru"' in f and "<code>s</code></a>" in f, f
    print("md ok")


def test_look():
    css, sp = (ST / "vg.css").read_text(encoding="utf-8"), (ST / "sp.js").read_text(encoding="utf-8")
    left = int(re.search(r"\.cc-row\.ch\.loose\.on::before \{ left:(\d+)px", css).group(1))
    assert left + 5 < 12 and 'paddingLeft = "12px"; row.classList.add("loose")' in (ST / "cc.js").read_text(encoding="utf-8")
    assert "background:var(--sp-bg, #f2f2f2)" in css
    src = ST.parent.parent / "board" / "src" / "theme.js"
    if src.exists():                                                        # the same colours as the board's own
        for k, bg in re.findall(r'key: "(\w+)".*?bg: "(#\w+)"', src.read_text(encoding="utf-8")):
            assert f'{k}: "{bg}"' in sp, (k, bg)
    key = re.search(r'"(TLDRAW_USER_DATA_v\d+)"', sp).group(1)
    assert key in (ST / "board" / "board.js").read_text(encoding="utf-8")
    print("look ok")


if __name__ == "__main__":
    test_find()
    test_md()
    test_look()
    print("OK")
