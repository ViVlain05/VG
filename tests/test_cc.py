"""CC mode backend: projects/chats store, message stub, stream-json folding.  Run:  python tests/test_cc.py"""
import os, sys, tempfile
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="vgcc")
os.environ["HOME"] = HOME                      # everything goes to a throwaway ~/Library/Application Support/VG/cc
_sup = Path(HOME) / "Library" / "Application Support" / "VG"      # the owner's Mac: Claude Code is on
_sup.mkdir(parents=True, exist_ok=True)
(_sup / "setup.json").write_text('{"done": true, "owner": true}')
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from flask import Flask  # noqa: E402
from app import cc  # noqa: E402
from app import ve_guard  # noqa: E402
# the VPN kill-switch must never touch the real VM / network from unit tests
ve_guard._prl = lambda args, timeout: (0, "")
ve_guard.ip_countries = lambda: ["CA"]
ve_guard.ip_now = lambda: ["1.1.1.1"]
ve_guard.connected_vpns = lambda: set()
ve_guard.default_iface = lambda: ""
ve_guard._route_monitor = lambda stop, kicks: None
ve_guard.GUEST_EVERY = 1e9
ve_guard.ve_llm.notify = lambda *a, **k: None     # no real macOS notifications from tests
ve_guard.STATE = Path(tempfile.mkdtemp(prefix="vgguard")) / "vpn_guard.json"
cc.AUTO_RUN = False                            # unit tests never start a real Claude turn

app = Flask(__name__)
app.register_blueprint(cc.bp, url_prefix="/cc")
C = app.test_client()


def test_store_and_projects():
    s = C.get("/cc/api/state").get_json()
    assert s["ok"] and s["projects"][0]["name"] == "Монтаж" and s["settings"]["model"] == cc.DEFAULT_MODEL
    assert s["settings"]["root"] == str(Path(HOME) / "Монтаж")
    r = C.post("/cc/api/project", json={"name": "Максим", "parent": "p_montage"}).get_json()
    assert r["ok"] and Path(r["project"]["path"]) == Path(HOME) / "Монтаж" / "Максим" and Path(r["project"]["path"]).is_dir()
    mx = r["project"]["id"]
    r = C.post("/cc/api/project", json={"name": "Сессия 2", "parent": mx}).get_json()
    assert r["project"]["parent"] == mx
    assert not C.post("/cc/api/project", json={"name": "Максим", "parent": "p_montage"}).get_json()["ok"]   # duplicate
    # an existing folder inside a known project becomes its child
    (Path(HOME) / "Монтаж" / "Михаил").mkdir()
    r = C.post("/cc/api/project", json={"path": str(Path(HOME) / "Монтаж" / "Михаил")}).get_json()
    assert r["ok"] and r["project"]["parent"] == "p_montage" and r["project"]["name"] == "Михаил"
    print("projects ok")
    return mx


def test_chat_flow(mx):
    C.post("/cc/api/settings", json={"project": mx, "model": "claude-opus-4-8", "effort": "max"})
    r = C.post("/cc/api/send", json={"text": "Сделай нарезку рилсов из подкаста https://x.ru/a выпуск 12", "files": ["/tmp/a.mp4"]}).get_json()
    assert r["ok"]
    ch = r["chat"]
    assert ch["project"] == mx and ch["cwd"].endswith("Монтаж/Максим") and ch["model"] == "claude-opus-4-8" and ch["effort"] == "max"
    assert ch["status"] == "waiting_backend" and ch["session_id"] is None and "ссылка" in ch["title"]
    assert r["messages"][0]["files"] == ["/tmp/a.mp4"]
    r = C.post("/cc/api/send", json={"chat": ch["id"], "text": "и ещё одно"}).get_json()
    assert len(r["messages"]) == 2 and len(r["chats"]) == 1 and r["chat"]["pending"] == r["messages"][1]["id"]
    assert C.get(f"/cc/api/chat/{ch['id']}").get_json()["messages"][1]["text"] == "и ещё одно"
    C.post(f"/cc/api/chat/{ch['id']}/rename", json={"title": "Рилсы Максим #12"})
    assert cc.load()["chats"][0]["title"] == "Рилсы Максим #12"
    # deleting the project removes it and its chats from VG; the folder stays on disk
    r = C.post(f"/cc/api/project/{mx}/delete").get_json()
    assert all(p["id"] != mx for p in r["projects"]) and not r["chats"]
    assert (Path(HOME) / "Монтаж" / "Максим").is_dir() and not (cc.CHATS / f"{ch['id']}.json").exists()
    print("chat flow ok")


def test_stream_events():
    chat, run = {"id": "c1", "session_id": None, "model": "opus"}, cc.new_run()
    evs = [
        {"type": "system", "subtype": "init", "session_id": "sess-1"},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "TodoWrite", "input": {"todos": [
            {"content": "Прочитать транскрипт", "activeForm": "Читаю транскрипт", "status": "completed"},
            {"content": "Выбрать куски", "activeForm": "Выбираю куски", "status": "in_progress"},
            {"content": "Собрать XML", "activeForm": "Собираю XML", "status": "pending"},
            {"content": "Проверить", "activeForm": "Проверяю", "status": "pending"}]}}]}},
    ]
    for e in evs:
        cc.apply_event(chat, run, e)
    assert chat["session_id"] == "sess-1" and run["pct"] == 25.0 and run["action"] == "Выбирает куски"
    cc.apply_event(chat, run, {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Read", "input": {"file_path": r"\\Mac\Home\Монтаж\Максим\transcript.srt"}}]}})
    assert run["detail"].startswith("Читаю") and run["action"] == "Выбирает куски" and run["pct"] == 25.0
    out = cc.apply_event(chat, run, {"type": "result", "is_error": False, "result": "Готово", "session_id": "sess-1",
                                     "total_cost_usd": 0.12})
    assert out == "Готово" and run["pct"] == 100.0 and run["cost"] == 0.12
    cmd, env = cc.build_command(chat)
    assert cmd[-2:] == ["--resume", "sess-1"] and "stream-json" in cmd
    assert cc.guest_path(str(Path(HOME) / "Монтаж" / "Максим")) == r"\\Mac\Home\Монтаж\Максим"
    assert cc.guest_path("/Volumes/UNTITLED/ИСХОДНИКИ/a.xml") == r"\\Mac\UNTITLED\ИСХОДНИКИ\a.xml"   # all host disks
    assert cc.guest_path("/tmp/x") == r"\\Mac\AllFiles\tmp\x" and cc.guest_path("rel/x") == ""
    print("stream events ok")


def test_effort_levels():
    """5 levels × Ultra on/off = 10 combos. Level -> CLAUDE_CODE_EFFORT_LEVEL (highest precedence) always;
    --effort <level> when Ultra is off, --effort ultracode when it is on (ultracode stays on at the env level)."""
    cli = {"low": "low", "medium": "medium", "high": "high", "extra": "xhigh", "max": "max"}
    assert tuple(cli) == cc.EFFORTS and cc.MODELS == ("claude-sonnet-5-6", "claude-sonnet-5-5", "claude-opus-5-6", "claude-opus-5-5", "claude-opus-4-8", "claude-opus-4-6", "claude-fable-5-2") \
        and not any("haiku" in m for m in cc.MODELS)
    assert cc.build_command({"model": "claude-fable-5-2"})[0][cc.build_command({"model": "x"})[0].index("--model") + 1] == "claude-fable-5-2"
    n = 0
    for lvl, real in cli.items():
        for ultra in (False, True):
            cmd, e = cc.build_command({"model": "sonnet", "effort": lvl, "ultra": ultra, "session_id": None})
            flag = "ultracode" if ultra else real
            assert cmd[cmd.index("--effort") + 1] == flag and e == {"CLAUDE_CODE_EFFORT_LEVEL": real}, (lvl, ultra)
            assert cmd.count("--effort") == 1 and cmd[cmd.index("--model") + 1] == cc.DEFAULT_MODEL and "--resume" not in cmd
            assert cmd[cmd.index("--append-system-prompt") + 1] == cc.ACTIVE_FORM_HINT
            assert cmd[cmd.index("--permission-mode") + 1] == "bypassPermissions" == cc.PERMISSION_MODE
            bat = cc.run_cmd_script({"model": "opus", "effort": lvl, "ultra": ultra, "session_id": "s-1"}, r"C:\x\claude.exe",
                                    r"\\Mac\Home\Монтаж", r"\\Mac\Home\.vg_llm\1\prompt.md", r"\\Mac\Home\.vg_llm\1\out.jsonl")
            assert f"set CLAUDE_CODE_EFFORT_LEVEL={real}\r\n" in bat and f"--effort {flag} " in bat and "--resume s-1" in bat
            assert bat.index("set CLAUDE_CODE") < bat.index("claude.exe") and "--permission-mode bypassPermissions" in bat
            n += 1
    assert n == 10
    assert cc.build_command({"model": "haiku", "effort": "bogus"})[0][cc.build_command({"model": "haiku"})[0].index("--model") + 1] == cc.DEFAULT_MODEL
    assert cc.effort_args("bogus") == (["--effort", "high"], {"CLAUDE_CODE_EFFORT_LEVEL": "high"})
    # the startup check: feed it `claude --help` / `--version`
    hlp = ("  --effort <level>   Effort level for the current session (low, medium, high, xhigh, max, ultracode)\n"
           "  --output-format <format>  text, json, stream-json\n  -r, --resume [value]  Resume a conversation\n"
           '  --permission-mode <mode>  (choices: "acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan")')
    ok = cc.check_cli_help(hlp, "2.1.330 (Claude Code)")
    assert ok["ok"] and ok["version"] == "2.1.330" and all(ok["levels"].values()) and ok["ultra_any_level"]
    old = cc.check_cli_help(hlp.replace(", xhigh", "").replace(", ultracode", ""), "2.0.10 (Claude Code)")
    assert old["ok"] and not old["levels"]["extra"] and not old["ultra_any_level"] and old["levels"]["max"]
    assert not cc.check_cli_help("Usage: claude [options]", "")["ok"]
    assert not cc.check_cli_help(hlp.replace("bypassPermissions", "x"), "2.1.331")["ok"]      # no full-access mode -> not ok
    from app import ve_llm
    assert ve_llm.PERMISSION_MODE == cc.PERMISSION_MODE
    # settings: an open chat takes model/effort changes for its next turn; old haiku settings migrate
    ch = C.post("/cc/api/send", json={"text": "проверка"}).get_json()["chat"]
    C.post("/cc/api/settings", json={"chat": ch["id"], "effort": "extra", "ultra": True, "model": "claude-fable-5-2"})
    c2 = cc._chat(cc.load(), ch["id"])
    assert c2["effort"] == "extra" and c2["ultra"] is True and c2["model"] == "claude-fable-5-2"
    cmd, env = cc.build_command(c2)
    assert env["CLAUDE_CODE_EFFORT_LEVEL"] == "xhigh" and cmd[cmd.index("--effort") + 1] == "ultracode"
    assert cc.load()["settings"]["ultra"] is True
    C.post("/cc/api/settings", json={"chat": ch["id"], "ultra": False})
    assert cc._chat(cc.load(), ch["id"])["ultra"] is False and cc.load()["settings"]["ultra"] is False
    assert not C.post("/cc/api/settings", json={"effort": "ultra"}).get_json()["settings"]["effort"] == "ultra"
    s = cc.load(); s["settings"]["effort"] = "ultra"; cc.save(s)          # v8 state migrates: max + the switch
    st = cc.load()["settings"]
    assert st["effort"] == "max" and st["ultra"] is True
    C.post("/cc/api/settings", json={"effort": "high", "ultra": False})
    assert not C.post("/cc/api/settings", json={"model": "haiku"}).get_json()["settings"]["model"] == "haiku"
    s = cc.load(); s["settings"]["model"] = "haiku"; cc.save(s)
    assert cc.load()["settings"]["model"] == cc.DEFAULT_MODEL
    s = cc.load(); s["settings"]["model"] = "opus"; s["chats"][0]["model"] = "claude-opus-4-7"; cc.save(s)   # old ids keep the pick
    assert cc.load()["settings"]["model"] == "claude-opus-5-5" and cc.load()["chats"][0]["model"] == "claude-opus-4-8"
    C.post(f"/cc/api/chat/{ch['id']}/delete")
    print("effort levels ok")


def test_progress_question_tokens():
    chat, run = {"id": "c9", "model": "opus"}, cc.new_run()
    run["started"] -= 600
    todos = [{"content": "Составить план", "activeForm": "Составляю план", "status": "completed"},
             {"content": "Рендер", "activeForm": "Рендерю ролики через ffmpeg", "status": "in_progress"},
             {"content": "Графика", "activeForm": "Создаю графику", "status": "pending"},
             {"content": "Проверка", "activeForm": "Проверяю", "status": "pending"}]
    cc.apply_event(chat, run, {"type": "assistant", "message": {
        "usage": {"input_tokens": 1000, "cache_read_input_tokens": 49000, "output_tokens": 0},
        "content": [{"type": "tool_use", "name": "TodoWrite", "input": {"todos": todos}}]}})
    assert run["action"] == "Идёт рендер" and run["pct"] == 25.0 and 1700 <= run["eta"] <= 1900
    assert run["ctx"]["used"] == 50000 and run["ctx"]["pct"] == 5.0
    cc.apply_event(chat, run, {"type": "result", "result": "", "modelUsage": {"claude-opus": {"contextWindow": 200000}}})
    assert run["ctx"]["window"] == 200000 and run["ctx"]["pct"] == 25.0
    import time as _t
    fut = int(_t.time()) + 3600
    assert C.get("/cc/api/state").get_json()["limits"] == {}                       # hidden until real data
    cc.apply_event(chat, run, {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "rateLimitType": "five_hour",
        "unifiedWindows": {"five_hour": {"utilization": 0.34, "resetsAt": fut}, "seven_day": {"utilization": 0.62, "resetsAt": fut + 86400}}}})
    lim = C.get("/cc/api/state").get_json()["limits"]
    assert lim["five_hour"] == {"pct": 34.0, "resets": fut} and lim["seven_day"]["pct"] == 62.0
    cc.apply_event(chat, run, {"type": "rate_limit_event", "rate_limit_info": {"utilization": 0.8, "rateLimitType": "five_hour", "resetsAt": fut}})
    assert C.get("/cc/api/state").get_json()["limits"]["five_hour"]["pct"] == 80.0      # older flat form
    cc.note_limits({"unifiedWindows": {"seven_day": {"utilization": 0.5, "resetsAt": 1}}})  # reset passed -> 0 %, kept
    assert cc.limits_now()["seven_day"] == {"pct": 0.0, "resets": None} and cc.limits_now()["five_hour"]["pct"] == 80.0
    cc.remember_limits({"five_hour": {"pct": 12.5, "resets": fut}, "junk": 1})               # exact numbers from the hub
    assert cc.limits_now()["five_hour"] == {"pct": 12.5, "resets": fut}
    assert cc._short_action("Создать графику и титры") == "Создаёт графику"
    assert cc._short_action("Хорошо, спасибо, создаю графику") == "Создаёт графику"
    assert cc._short_action("Нарезаю рилсы по таймкодам") == "Нарезает рилсы"
    # AskUserQuestion -> chat.question; the answer becomes the next turn (pending, resumed later)
    ch = C.post("/cc/api/send", json={"text": "нарежь"}).get_json()["chat"]
    s = cc.load(); c = cc._chat(s, ch["id"])
    cc.apply_event(c, cc.new_run(), {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tu1",
        "name": "AskUserQuestion", "input": {"questions": [
            {"question": "Формат?", "header": "Формат", "multiSelect": False,
             "options": [{"label": "9:16", "description": "Reels"}, {"label": "4:5", "description": "Лента"}]},
            {"question": "Что добавить?", "header": "Титры", "multiSelect": True,
             "options": [{"label": "Субтитры", "description": ""}, {"label": "Логотип", "description": ""}]}]}}]}})
    assert c["status"] == "question" and len(c["question"]["questions"]) == 2 and c["question"]["questions"][1]["multi"]
    cc.save(s)
    assert not C.post(f"/cc/api/chat/{ch['id']}/answer", json={"answers": ["9:16"]}).get_json()["ok"]
    r = C.post(f"/cc/api/chat/{ch['id']}/answer", json={"answers": ["9:16", ["Субтитры", "свой вариант"]]}).get_json()
    assert r["ok"] and "question" not in r["chat"] and r["chat"]["status"] == "waiting_backend"
    last = r["messages"][-1]
    assert last["kind"] == "answer" and r["chat"]["pending"] == last["id"]
    assert last["text"] == "Формат? → 9:16\nЧто добавить? → Субтитры, свой вариант"
    C.post(f"/cc/api/chat/{ch['id']}/delete")
    print("progress/question/tokens ok")


def test_archive_delete_sessions():
    """Archive/restore/delete in VG + the Claude Code session files in the VM (queued, gated, never boots the VM)."""
    from app import ve_llm
    s = cc.load()
    pr = C.post("/cc/api/project", json={"name": "Клиент", "parent": "p_montage"}).get_json()["project"]
    sub = C.post("/cc/api/project", json={"name": "Сессия", "parent": pr["id"]}).get_json()["project"]
    a = C.post("/cc/api/send", json={"text": "раз", "project": pr["id"]}).get_json()["chat"]
    b = C.post("/cc/api/send", json={"text": "два", "project": sub["id"]}).get_json()["chat"]
    c = C.post("/cc/api/send", json={"text": "три", "project": "p_montage"}).get_json()["chat"]
    s = cc.load()
    for ch, sid in ((a, "11111111-aaaa"), (b, "22222222-bbbb"), (c, None)):
        cc._chat(s, ch["id"])["session_id"] = sid
    cc.save(s)
    # archive the project: it, its sub-project and their chats are hidden; sessions queued for archiving
    r = C.post(f"/cc/api/project/{pr['id']}/archive").get_json()
    arch = {p["id"] for p in r["projects"] if p.get("archived")}
    assert arch == {pr["id"], sub["id"]}
    assert {x["id"] for x in r["chats"] if x.get("archived")} == {a["id"], b["id"]}
    ops = cc.read_json(cc.OPS, [])
    assert sorted((o["op"], o["session_id"]) for o in ops) == [("archive", "11111111-aaaa"), ("archive", "22222222-bbbb")]
    # restore the sub-project: parents come back too; the latest wish per session wins
    r = C.post(f"/cc/api/project/{sub['id']}/restore").get_json()
    assert not any(p.get("archived") for p in r["projects"] if p["id"] in (pr["id"], sub["id"]))
    ops = {o["session_id"]: o["op"] for o in cc.read_json(cc.OPS, [])}
    assert ops == {"11111111-aaaa": "archive", "22222222-bbbb": "restore"}
    # chat-level archive / restore / delete
    C.post(f"/cc/api/chat/{c['id']}/archive")
    assert cc._chat(cc.load(), c["id"])["archived"] is True
    C.post(f"/cc/api/chat/{c['id']}/restore")
    assert cc._chat(cc.load(), c["id"])["archived"] is False
    C.post(f"/cc/api/chat/{c['id']}/delete")
    assert not cc._chat(cc.load(), c["id"])
    # deleting the project drops it, the sub-project and their chats; sessions -> delete; folders stay on disk
    r = C.post(f"/cc/api/project/{pr['id']}/delete").get_json()
    assert not any(p["id"] in (pr["id"], sub["id"]) for p in r["projects"])
    assert not any(x["id"] in (a["id"], b["id"]) for x in r["chats"]) and r["pending_ops"] == 2
    assert {o["op"] for o in cc.read_json(cc.OPS, [])} == {"delete"}
    assert Path(sub["path"]).is_dir()

    # applying: not CA -> nothing touches the VM; VM not running -> nothing; CA + running -> PowerShell per session
    calls = []
    saved = (ve_llm.gate, ve_llm.vm_pick, ve_llm.guest_ps)
    try:
        ve_llm.guest_ps = lambda vm, script, t=40: (calls.append(script), (0, "VG_SESSION delete 1"))[1]
        ve_llm.gate = lambda force=False, vm=None: (False, "NL")
        ve_llm.vm_pick = lambda name=None: {"name": "Windows 11", "state": "running"}
        assert cc.apply_ops() == 0 and calls == []
        ve_llm.gate = lambda force=False, vm=None: (True, "CA")
        ve_llm.vm_pick = lambda name=None: {"name": "Windows 11", "state": "suspended"}
        assert cc.apply_ops() == 0 and calls == []
        ve_llm.vm_pick = lambda name=None: {"name": "Windows 11", "state": "running"}
        def blocked(vm, script, t=40):
            raise ve_llm.VpnBlocked("Windows", "NL")
        ve_llm.guest_ps = blocked
        assert cc.apply_ops() == 0 and len(cc.read_json(cc.OPS, [])) == 2      # VPN dropped meanwhile: kept
        ve_llm.guest_ps = lambda vm, script, t=40: (calls.append(script), (0, "VG_SESSION delete 1"))[1]
        assert cc.apply_ops() == 2 and cc.read_json(cc.OPS, []) == []
        assert all("$op = 'delete'" in x and ".claude\\projects" in x for x in calls)
        assert any("11111111-aaaa" in x for x in calls) and any("22222222-bbbb" in x for x in calls)
    finally:
        ve_llm.gate, ve_llm.vm_pick, ve_llm.guest_ps = saved
    print("archive/delete/sessions ok")


def test_project_menu_actions():
    p = C.post("/cc/api/project", json={"name": "Переезд", "parent": "p_montage"}).get_json()["project"]
    C.post(f"/cc/api/project/{p['id']}/rename", json={"name": "Переезд 2"})
    assert cc._proj(cc.load(), p["id"])["name"] == "Переезд 2"
    new = Path(HOME) / "Новая папка"
    new.mkdir()
    r = C.post(f"/cc/api/project/{p['id']}/rebind", json={"path": str(new)}).get_json()
    assert r["ok"] and cc._proj(cc.load(), p["id"])["path"] == str(new)
    assert not C.post(f"/cc/api/project/{p['id']}/rebind", json={"path": str(Path(HOME) / "нет")}).get_json()["ok"]
    print("project menu ok")


def test_skills():
    """Скиллы: frontmatter, VM scan (prlctl faked) -> cache, project skills, staging folder/zip/md, upload, delete."""
    import json as _j, zipfile
    from app import ve_llm
    assert cc.parse_frontmatter("---\nname: podcast-montazh\ndescription: Монтаж XML\n---\n# x") == \
        {"name": "podcast-montazh", "description": "Монтаж XML"}
    assert cc.parse_frontmatter("---\nname: a\ndescription: >\n  две\n  строки\nother: 1\n---")["description"] == "две строки"
    calls, state = [], {"vm": "running"}
    raw = [{"path": r"C:\Users\v\.claude\skills\podcast-montazh\SKILL.md", "dir": r"C:\Users\v\.claude\skills\podcast-montazh",
            "folder": "podcast-montazh", "source": "user", "mtime": 1, "text": "---\nname: podcast-montazh\ndescription: XML подкаста\n---\nbody"},
           {"path": r"C:\x\synced\pdf\SKILL.md", "dir": r"C:\x\synced\pdf", "folder": "pdf", "source": "app", "mtime": 1,
            "text": "---\nname: pdf\ndescription: PDF\n---"}]

    def fake_ps(name, script, timeout=40):
        calls.append(script)
        if "VG_SKILLS=" in script:
            return 0, "VG_SKILLS=" + _j.dumps(raw)
        if "Copy-Item" in script:
            return 0, "VG_EXISTS" if "-not $false" in script and "dup" in script else "VG_OK"
        if "Remove-Item" in script:
            return 0, "VG_OK"
        return 1, ""
    saved = (ve_llm.guest_ps, ve_llm.vm_pick)
    ve_llm.guest_ps = fake_ps
    ve_llm.vm_pick = lambda name=None: {"name": "Windows 11", "state": state["vm"]}
    try:
        # project skill on the Mac
        pr = cc.load()["projects"][0]
        sk = Path(pr["path"]) / ".claude" / "skills" / "local"
        sk.mkdir(parents=True)
        (sk / "SKILL.md").write_text("---\nname: local\ndescription: Проектный\n---\n", encoding="utf-8")
        r = C.get("/cc/api/skills?refresh=1").get_json()
        assert r["ok"] and [x["source"] for x in r["items"]] == ["user", "project", "app"], r["items"]
        assert "text" not in r["items"][0] and r["items"][0]["name"] == "podcast-montazh" and not r["error"]
        assert C.get("/cc/api/skill", query_string={"path": raw[0]["path"]}).get_json()["skill"]["text"].endswith("body")
        # Windows off: the cached list still shows, refresh reports why
        state["vm"] = "stopped"
        n = len(calls)
        r = C.get("/cc/api/skills?refresh=1").get_json()
        assert r["error"] and len(r["items"]) == 3 and len(calls) == n          # nothing sent to a stopped VM
        assert not C.post("/cc/api/skills/upload", json={"path": str(sk)}).get_json()["ok"]
        state["vm"] = "running"
        # staging: folder, zip, bare SKILL.md
        d, name = cc._stage_skill(sk)
        assert name == "local" and (d / "SKILL.md").exists(); shutil_rm(d.parent)
        z = Path(HOME) / "s.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("my-skill/SKILL.md", "---\nname: my-skill\n---\n"); f.writestr("my-skill/tools/a.py", "x")
            f.writestr("__MACOSX/my-skill/._SKILL.md", "junk")
        d, name = cc._stage_skill(z)
        assert name == "my-skill" and (d / "tools" / "a.py").exists(); shutil_rm(d.parent)
        md = Path(HOME) / "SKILL.md"; md.write_text("---\nname: solo\n---\n", encoding="utf-8")
        d, name = cc._stage_skill(md)
        assert name == "solo" and [x.name for x in d.iterdir()] == ["SKILL.md"]; shutil_rm(d.parent)
        # upload goes through \\Mac\Home staging -> %USERPROFILE%\.claude\skills\<name>
        r = C.post("/cc/api/skills/upload", json={"path": str(z)}).get_json()
        cp = [c for c in calls if "Copy-Item" in c][-1]
        assert r["ok"] and r["name"] == "my-skill" and "\\\\Mac\\Home\\.vg_llm\\skillup\\" in cp and ".claude\\skills\\my-skill" in cp, cp
        assert not list((ve_llm.STAGE / "skillup").glob("*/*"))               # staging cleaned
        dup = Path(HOME) / "dup"; dup.mkdir(); (dup / "SKILL.md").write_text("---\nname: dup\n---", encoding="utf-8")
        r = C.post("/cc/api/skills/upload", json={"path": str(dup)}).get_json()
        assert r["exists"] and not r["ok"]
        assert C.post("/cc/api/skills/upload", json={"path": str(dup), "replace": True}).get_json()["ok"]
        # delete: user skill -> in the VM; app skill refused; project skill -> folder on the Mac
        assert C.post("/cc/api/skills/delete", json={"path": raw[0]["path"]}).get_json()["ok"]
        assert ".claude\\skills\\podcast-montazh" in [c for c in calls if "Remove-Item" in c][-1]
        assert not C.post("/cc/api/skills/delete", json={"path": raw[1]["path"]}).get_json()["ok"]
        assert C.post("/cc/api/skills/delete", json={"path": str(sk / "SKILL.md")}).get_json()["ok"] and not sk.exists()
        assert cc.find_skill("podcast-montazh")["source"] == "user"
    finally:
        ve_llm.guest_ps, ve_llm.vm_pick = saved
    print("skills ok")


def test_vpn_interrupt_continue():
    """Kill-switch during a turn -> «Прервано: VPN»; «Продолжить» resumes the same session with a continue note."""
    from app import ve_llm
    saved = {k: getattr(ve_llm, k) for k in ("vm_pick", "preflight", "probe_claude", "gate", "guest")}
    ve_guard._state.clear(); ve_guard.STATE.unlink(missing_ok=True)
    ve_llm.vm_pick = lambda name=None: {"name": "Windows 11", "state": "running"}
    ve_llm.preflight = lambda name: None
    ve_llm.probe_claude = lambda name, force=False: {"ok": True, "path": "claude", "home": r"\\Mac\Home"}
    ve_llm.gate = lambda force=False, vm=None: (True, "CA")

    def guest(name, args, timeout):
        ve_guard.trip("тест", name)           # VPN dropped mid-turn (prlctl faked above)
        return 1, ""
    ve_llm.guest = guest
    try:
        r = C.post("/cc/api/send", json={"text": "Сделай рилсы"}).get_json()
        cid = r["chat"]["id"]
        try:
            cc.run_turn(cid, timeout=5)
            raise AssertionError("no interrupt")
        except ve_llm.VpnInterrupted:
            pass
        c = cc._chat(cc.load(), cid)
        assert c["status"] == "interrupted" and c["status_text"] == "Прервано: VPN" and c["interrupted"], c
        # no session yet -> «Продолжить» re-sends the same message
        r = C.post(f"/cc/api/chat/{cid}/continue", json={}).get_json()
        c = cc._chat(cc.load(), cid)
        assert r["ok"] and c["status"] == "waiting_backend" and c["pending"] == c["interrupted"]
        # with a session -> a short continue message, --resume
        cc._update_chat(cid, lambda x: x.update(status="interrupted", session_id="sess-1"))
        r = C.post(f"/cc/api/chat/{cid}/continue", json={}).get_json()
        m = r["messages"][-1]
        assert m["kind"] == "continue" and "Продолжай" in m["text"] and cc._chat(cc.load(), cid)["pending"] == m["id"]
        assert "--resume" in cc.build_command(cc._chat(cc.load(), cid))[0]
        assert not C.post(f"/cc/api/chat/{cid}/continue", json={}).get_json()["ok"]     # only after an interrupt
    finally:
        for k, v in saved.items():
            setattr(ve_llm, k, v)
        ve_guard._state.clear(); ve_guard.STATE.unlink(missing_ok=True)
    print("vpn interrupt/continue ok")


def shutil_rm(p):
    import shutil
    shutil.rmtree(p, ignore_errors=True)



def test_plain_chats_and_retention():
    """Plain chats: «plain» settings -> no project, cwd ~; pruned after PLAIN_CHAT_DAYS unopened; project chats stay."""
    import time as _t
    r = C.post("/cc/api/settings", json={"plain": True}).get_json()
    assert r["settings"]["project"] is None and r["settings"]["cwd"] == HOME
    c = C.post("/cc/api/send", json={"text": "просто чат"}).get_json()["chat"]
    assert c["project"] is None and c["cwd"] == HOME
    C.post("/cc/api/settings", json={"project": "p_montage"})
    pc = C.post("/cc/api/send", json={"text": "проектный"}).get_json()["chat"]
    old = _t.time() - (cc.PLAIN_CHAT_DAYS + 1) * 86400
    for x in (c, pc):
        cc._update_chat(x["id"], lambda y: y.update(updated=old, created=old, opened=old, status="done"))
    (cc.CHATS / f"{c['id']}.local.json").write_text("{}")
    assert cc.prune_plain_chats() == 1
    ids = {x["id"] for x in cc.load()["chats"]}
    assert c["id"] not in ids and pc["id"] in ids
    assert not (cc.CHATS / f"{c['id']}.json").exists() and not (cc.CHATS / f"{c['id']}.local.json").exists()
    # opening a chat refreshes «opened»
    c2 = C.post("/cc/api/send", json={"text": "ещё", "chat": None, "project": None, "cwd": HOME}).get_json()["chat"]
    cc._update_chat(c2["id"], lambda y: y.update(opened=old, updated=old, created=old, status="done"))
    C.get(f"/cc/api/chat/{c2['id']}")
    assert cc.prune_plain_chats() == 0
    print("plain chats ok")

def test_import_windows():
    """Claude Code chats from Windows: projects keep their C:\\ folder, chats keep session_id -> the next turn pushd's
    into that folder and --resume's the same session; importing twice adds nothing; the bundle is used once."""
    import json as _j
    b = {"projects": [{"key": "k1", "name": "YouTube", "path": r"C:\Users\user\Music\YouTube"}],
         "chats": [{"session_id": "sess-win-1", "project_key": "k1", "title": "Монтаж", "cwd": r"C:\Users\user\Music\YouTube",
                    "model": "claude-haiku-5-5", "created": 1.0, "updated": 2.0,
                    "messages": [{"role": "user", "text": "привет", "ts": 1.0}, {"role": "assistant", "text": "здравствуй", "ts": 2.0}]}]}
    cc.IMPORT.write_text(_j.dumps(b), encoding="utf-8")
    cc.import_pending()
    assert not cc.IMPORT.exists() and cc.IMPORT.with_name("import_done.json").exists()
    assert cc.import_bundle(b) == {"projects": 1, "chats": 0}
    s = cc.load()
    c = next(x for x in s["chats"] if x.get("session_id") == "sess-win-1")
    p = next(x for x in cc.public(s)["projects"] if x["id"] == c["project"])
    assert p["win"] and p["exists"] and c["status"] == "done" and c["device"] == "mac" and c["model"] in cc.MODELS
    assert [m["role"] for m in cc.messages(c["id"])] == ["user", "assistant"]
    assert cc.guest_path(c["cwd"]) == r"C:\Users\user\Music\YouTube"
    bat = cc.run_cmd_script(c, "claude.exe", cc.guest_path(c["cwd"]), "p.md", "o.jsonl")
    assert r'pushd "C:\Users\user\Music\YouTube"' in bat and "--resume sess-win-1" in bat
    r = C.post("/cc/api/send", json={"text": "новый в этом проекте", "project": p["id"]}).get_json()
    assert r["chat"]["cwd"] == r"C:\Users\user\Music\YouTube" and r["chat"]["device"] == "mac"
    assert C.post(f"/cc/api/project/{p['id']}/reveal", json={}).get_json()["ok"] is False
    assert cc.queue_ops([c], "delete") == 0                   # the Windows originals are never deleted from VG
    print("import windows ok")


FAKE_PC = r'''
import json, sys
if "--put" in sys.argv:
    data = sys.stdin.buffer.read()
    print(json.dumps({"ok": True, "bytes": len(data)})); sys.exit(0)
req = json.loads(sys.stdin.read())
assert all(f.get("uploaded") and "b64" not in f for f in req["files"])
assert req["args"][0] == "-p" and req["cid"]
if "упал" in req["prompt"]:
    print("VPN упал — Claude Code остановлен", file=sys.stderr); sys.exit(42)
files = [f["name"] for f in req["files"]]
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s-pc-1"}))
print(json.dumps({"type": "result", "subtype": "success", "result": "ok " + ",".join(files), "session_id": "s-pc-1"}))
'''


def test_pc_engine():
    """Claude Code on the home PC: the request goes over ssh (here a fake), files travel inside it, a VPN cut there
    marks the chat interrupted; the PC tab shows only once the PC sandbox reported in."""
    import sys as _s
    from app import pc_remote
    cc.PC_SSH = [_s.executable, "-c", FAKE_PC]
    pc_remote.health = lambda max_age=10.0: {"online": True, "cc": {"installed": True, "ok": True}}
    pc_remote.health_cached = lambda max_age=20.0: {"online": True, "cc": {"installed": True, "ok": True}}
    pc_remote.configured = lambda: True
    from app import devices
    assert "pc" not in [e["key"] for e in cc._engines_public()["engines"]]          # no separate tab any more
    assert devices.prefs()["order"] == ["mac", "pc"] and devices.resolve("cc", "pc") == "pc"
    C.post("/cc/api/settings", json={"device": "auto"})
    C.post("/api/devices", json={})                                               # (no app here: route via cc only)
    p = devices.read_json(devices.F, {}); p["order"] = ["pc", "mac"]; devices.write_json(devices.F, p)
    assert devices.resolve("cc") == "pc"                                           # auto: PC first and free
    pc_remote.health_cached = lambda max_age=20.0: {"online": True, "cc": {"installed": True, "ok": True, "claude": 1}}
    assert devices.resolve("cc") == "mac"                                          # PC busy -> next in order
    pc_remote.health_cached = lambda max_age=20.0: {"online": True, "cc": {"installed": True, "ok": True}}
    f = Path(HOME) / "clip.txt"
    f.write_text("x")
    r = C.post("/cc/api/send", json={"text": "привет", "files": [str(f)], "engine": "claude"}).get_json()
    cid = r["chat"]["id"]
    assert r["chat"]["engine"] == "claude" and r["chat"]["device"] == "pc" and r["chat"]["status_text"] == cc.WAITING_PC
    assert cc.run_turn_pc(cid) == "ok clip.txt"
    big = Path(HOME) / "big.bin"
    with open(big, "wb") as fh:
        fh.truncate(cc.PC_FILE_MAX + 1)
    try:
        cc.check_pc_files([big])
        raise AssertionError("no limit")
    except cc.PcError as e:
        assert "150 МБ" in str(e)
    cc.check_pc_files([f] * 50)                       # any number of files
    mid = Path(HOME) / "mid.bin"
    with open(mid, "wb") as fh:
        fh.truncate(cc.PC_FILE_MAX - 1)
    cc.check_pc_files([mid] * 6)                      # ~900 MB together is fine
    try:
        cc.check_pc_files([mid] * 7)                  # ~1.05 GB
        raise AssertionError("no total limit")
    except cc.PcError as e:
        assert "до 1 ГБ" in str(e)
    big.unlink(); mid.unlink()
    c = cc._chat(cc.load(), cid)
    assert c["status"] == "done" and c["session_id"] == "s-pc-1"
    C.post("/cc/api/send", json={"chat": cid, "text": "проверка: упал"})
    try:
        cc.run_turn_pc(cid)
        raise AssertionError("no error")
    except cc.PcError:
        pass
    assert cc._chat(cc.load(), cid)["status"] == "interrupted"
    pc_remote.health = lambda max_age=10.0: {"online": False}
    C.post("/cc/api/send", json={"chat": cid, "text": "ещё"})
    assert cc.run_turn_pc(cid) == ""                     # 2026-12-08: parked, not an error
    c = cc._chat(cc.load(), cid)
    assert c["status"] == "waiting_backend" and c["wait"] == "pc_vpn" and "не в сети" in c["status_text"] and c["pending"]
    kicks = []
    pc_remote.cc_reconnect = lambda: kicks.append(1) or "k1"
    pc_remote.health = lambda max_age=10.0: {"online": True, "cc": {"installed": True, "ok": False}}
    cc._pc_kick["t"] = 0.0
    assert cc.run_turn_pc(cid) == "" and kicks == [1]    # VPN down: the PC is asked to reconnect, message waits
    assert "Жду VPN на компе" in cc._chat(cc.load(), cid)["status_text"]
    assert cc._wait_ready("pc_vpn") is False
    pc_remote.health = lambda max_age=10.0: {"online": True, "cc": {"installed": True, "ok": True}}
    assert cc._wait_ready("pc_vpn") is True               # the wait loop would send it now
    print("pc engine ok")


if __name__ == "__main__":
    mx = test_store_and_projects()
    test_chat_flow(mx)
    test_stream_events()
    test_effort_levels()
    test_progress_question_tokens()
    test_archive_delete_sessions()
    test_project_menu_actions()
    test_skills()
    test_vpn_interrupt_continue()
    test_plain_chats_and_retention()
    test_import_windows()
    test_pc_engine()
    print("all ok")
