"""Чаты из ChatGPT / Grok / Claude: разбор выгрузок, слияние в VG, экспорт, продолжение.  Run:  python tests/test_chats_io.py"""
import io, json, os, sys, tempfile, zipfile
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="vgchats")
os.environ["HOME"] = HOME
os.environ["APPDATA"] = HOME
_sup = Path(HOME) / "Library" / "Application Support" / "VG"
_sup.mkdir(parents=True, exist_ok=True)
(_sup / "setup.json").write_text('{"done": true, "owner": true}')
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import cc, chats_io  # noqa: E402
cc.AUTO_RUN = False
D = Path(tempfile.mkdtemp(prefix="vgchatsin"))

GPT = [{"title": "Тест ветки", "create_time": 1733500000.5, "update_time": 1733500100, "conversation_id": "abc12345-xx",
        "current_node": "n3", "mapping": {
            "root": {"id": "root", "message": None, "parent": None, "children": ["n1"]},
            "n1": {"id": "n1", "parent": "root", "children": ["n2a", "n2"], "message": {"author": {"role": "user"}, "create_time": 1733500001, "content": {"content_type": "text", "parts": ["Привет"]}, "metadata": {}}},
            "n2a": {"id": "n2a", "parent": "n1", "children": [], "message": {"author": {"role": "assistant"}, "create_time": 1733500002, "content": {"content_type": "text", "parts": ["СТАРАЯ ВЕТКА"]}, "metadata": {}}},
            "n2": {"id": "n2", "parent": "n1", "children": ["n3"], "message": {"author": {"role": "assistant"}, "create_time": 1733500003, "content": {"content_type": "text", "parts": ["Здравствуй"]}, "metadata": {}}},
            "n3": {"id": "n3", "parent": "n2", "children": [], "message": {"author": {"role": "user"}, "create_time": 1733500004, "content": {"content_type": "multimodal_text", "parts": [{"content_type": "image_asset_pointer"}, "что на фото?"]}, "metadata": {}}}}},
       {"title": "Пустой", "create_time": 1733400000, "mapping": {}, "id": "zzz"}]
GROK = {"conversations": [{"conversation": {"id": "g1234567", "title": "Грок тест", "create_time": "2026-11-01T10:00:00.123456789Z"},
                           "responses": [{"response": {"message": "ответ", "sender": "ASSISTANT", "create_time": {"$date": {"$numberLong": "1793527205000"}}}},
                                         {"response": {"message": "вопрос", "sender": "human", "create_time": {"$date": "2026-11-01T10:00:01Z"}}}]}]}
CLAUDE = [{"uuid": "cl-1", "name": "Клод чат", "created_at": "2026-10-01T10:00:00Z", "updated_at": "2026-10-01T10:05:00Z",
           "project_uuid": "pr1", "chat_messages": [{"sender": "human", "text": "hi", "created_at": "2026-10-01T10:00:00Z"},
                                                   {"sender": "assistant", "text": "", "content": [{"type": "text", "text": "hello"}], "created_at": "2026-10-01T10:00:05Z"}]}]


def zipped(name, files):
    p = D / name
    with zipfile.ZipFile(p, "w") as z:
        for n, d in files.items():
            z.writestr(n, json.dumps(d))
    return p


def chats(engine):
    return [c for c in cc.load()["chats"] if c.get("engine") == engine and c.get("src")]


def test_import_and_reimport():
    r = chats_io.import_file(str(zipped("gpt.zip", {"conversations.json": GPT})), "codex")
    assert r["source"] == "ChatGPT" and r["added"] == 1, r          # пустой чат пропущен
    c = chats("codex")[0]
    msgs = cc.messages(c["id"])
    assert [m["text"] for m in msgs] == ["Привет", "Здравствуй", "[картинка]\nчто на фото?"]   # только видимая ветка
    proj = next(p for p in cc.load()["projects"] if p["id"] == c["project"])
    assert proj["engine"] == "codex" and proj["name"] == "Чаты из ChatGPT" and Path(proj["path"]).is_dir() and c["cwd"] == proj["path"]
    r = chats_io.import_file(str(zipped("gpt.zip", {"conversations.json": GPT})), "codex")
    assert r["added"] == 0 and r["same"] == 1, r
    GPT[0]["mapping"]["n3"]["children"] = ["n4"]
    GPT[0]["mapping"]["n4"] = {"id": "n4", "parent": "n3", "children": [], "message": {"author": {"role": "assistant"}, "create_time": 1733500005, "content": {"content_type": "text", "parts": ["кот"]}, "metadata": {}}}
    GPT[0]["current_node"] = "n4"
    r = chats_io.import_file(str(D / "gpt.json"), "codex") if False else chats_io.import_file(str(zipped("gpt2.zip", {"conversations.json": GPT})), "codex")
    assert r["updated"] == 1 and len(cc.messages(c["id"])) == 4, r
    print("chatgpt ok")


def test_grok_and_claude():
    r = chats_io.import_file(str(zipped("grok.zip", {"ttl/30d/export_data/x/prod-grok-backend.json": GROK})), "grok")
    assert r["source"] == "Grok" and r["added"] == 1
    c = chats("grok")[0]
    assert [m["role"] for m in cc.messages(c["id"])] == ["user", "assistant"] and c["title"] == "Грок тест"
    p = D / "conversations.json"
    p.write_text(json.dumps(CLAUDE))
    r = chats_io.import_file(str(p), "claude")
    assert r["source"] == "Claude" and r["added"] == 1
    c = chats("claude")[0]
    assert [m["text"] for m in cc.messages(c["id"])] == ["hi", "hello"] and c["model"] == cc.DEFAULT_MODEL
    print("grok + claude ok")


def test_grok_web_branch():
    d = {"id": "w1", "title": "Веб", "createTime": "2026-12-01T10:00:00Z", "modifyTime": "2026-12-01T10:10:00Z", "project": "Ролики",
         "nodes": [{"responseId": "a", "sender": "human"}, {"responseId": "b", "parentResponseId": "a"},
                   {"responseId": "b2", "parentResponseId": "a"}, {"responseId": "c", "parentResponseId": "b2"}],
         "responses": [{"responseId": "a", "message": "q", "sender": "human", "createTime": "2026-12-01T10:00:00Z"},
                       {"responseId": "b", "message": "old", "sender": "assistant", "createTime": "2026-12-01T10:00:05Z"},
                       {"responseId": "b2", "message": "new", "sender": "assistant", "createTime": "2026-12-01T10:01:00Z"},
                       {"responseId": "c", "message": "q2", "sender": "human", "createTime": "2026-12-01T10:02:00Z"}]}
    ch = chats_io.parse_grok_web(d)
    assert [m["text"] for m in ch["messages"]] == ["q", "new", "q2"] and ch["project"] == "Ролики"
    ch["src"] = "grok:w1"
    chats_io.merge("grok", "grok", [ch])
    c = next(c for c in chats("grok") if c["src"] == "grok:w1")
    assert next(p for p in cc.load()["projects"] if p["id"] == c["project"])["name"] == "Ролики · Grok"
    print("grok web ok")


def test_continue_and_keep():
    c = chats("codex")[0]
    msgs = cc.messages(c["id"])
    new = {"id": "mnew", "role": "user", "text": "продолжим", "files": [], "ts": 1}
    out = chats_io.with_history(c, new)
    assert "Прошлая переписка" in out["text"] and "Здравствуй" in out["text"] and out["text"].endswith("продолжим") and new["text"] == "продолжим"
    cc.save_messages(c["id"], msgs + [new])          # продолжили в VG -> повторный импорт не трогает
    r = chats_io.import_file(str(D / "gpt2.zip"), "codex")
    assert r["kept"] == 1, r
    c2 = dict(c, session_id="s1")
    assert chats_io.with_history(c2, new) is new      # своя сессия уже есть — история не нужна
    print("continue ok")


def test_export_roundtrip():
    dest = D / "out.zip"
    r = chats_io.export_zip("grok", dest)
    assert r["chats"] == 2
    with zipfile.ZipFile(dest) as z:
        names = z.namelist()
        assert "vg_chats.json" in names and sum(n.startswith("md/") for n in names) == 2
        md = next(z.read(n).decode() for n in names if n.startswith("md/") and "Грок" in n)
        assert "## Я ·" in md and "вопрос" in md
    src, items = chats_io.parse_file(dest)
    assert src == "vg" and {i["src"] for i in items} == {"grok:g1234567", "grok:w1"}
    r = chats_io.merge("grok", "vg", items)          # тот же компьютер: те же src -> без дублей
    assert r["added"] == 0 and r["same"] == 2, r
    print("export ok")


def test_prune_spares_imported():
    s = cc.load()
    for c in s["chats"]:
        if c.get("src"):
            c["project"], c["opened"], c["updated"], c["created"] = None, 1, 1, 1
    cc.save(s)
    cc.prune_plain_chats()
    assert len([c for c in cc.load()["chats"] if c.get("src")]) == 4
    print("prune ok")


def test_reader_cmd():
    cmd = chats_io._reader_cmd("pull", "grok", "k", "o")
    assert cmd[-5:] == ["--vg-web", "pull", "grok", "k", "o"] and cmd[1].endswith("main.py")
    print("reader cmd ok")


if __name__ == "__main__":
    test_import_and_reimport()
    test_grok_and_claude()
    test_grok_web_branch()
    test_continue_and_keep()
    test_export_roundtrip()
    test_prune_spares_imported()
    test_reader_cmd()
    print("ALL OK")
