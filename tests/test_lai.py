"""Local AI as an agent: own skills, personalization, memory (remember/forget + injection), search/read of past chats,
per-engine projects, dictation timestamp stripping.  Uses the mock OpenAI server from test_local; never touches the VM.
Run:  python tests/test_lai.py"""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_local as T  # noqa: E402  (isolated HOME + VM/VPN stubs)
from app import cc, lai, local_agent, local_llm  # noqa: E402

C, H = T.C, T.H


def test_skills():
    src = Path(tempfile.mkdtemp(prefix="sk")) / "brief-writer"
    src.mkdir()
    (src / "SKILL.md").write_text("---\nname: brief-writer\ndescription: Пишет брифы для монтажа\n---\n# Бриф\nШаги…\n")
    r = C.post("/cc/api/lai/skills/upload", json={"path": str(src)}).get_json()
    assert r["ok"] and r["name"] == "brief-writer", r
    assert (lai.SKILLS_DIR / "brief-writer" / "SKILL.md").exists()
    r = C.post("/cc/api/lai/skills/upload", json={"path": str(src)}).get_json()
    assert r.get("exists") and not r["ok"]
    items = C.get("/cc/api/lai/skills").get_json()["items"]
    x = next(i for i in items if i["name"] == "brief-writer")
    assert x["source"] == "lai" and "text" not in x
    t = C.get("/cc/api/lai/skill?path=" + x["path"]).get_json()
    assert "Шаги" in t["skill"]["text"]
    assert "brief-writer: Пишет брифы" in lai.prompt_block("")
    assert "Шаги" in local_agent.run_tool("load_skill", {"name": "brief-writer"}, str(Path.home()))
    assert "нет такого скилла" in local_agent.run_tool("load_skill", {"name": "nope"}, str(Path.home())).lower()
    # outside the skills folder / Claude's read-only ones are refused
    for bad in ("/etc/hosts", "claude:/x/SKILL.md", str(lai.SKILLS_DIR)):
        r = C.post("/cc/api/lai/skills/delete", json={"path": bad}).get_json()
        assert not r["ok"], bad
    r = C.post("/cc/api/lai/skills/delete", json={"path": x["path"]}).get_json()
    assert r["ok"] and not (lai.SKILLS_DIR / "brief-writer").exists()
    print("skills ok")


def test_persona_memory():
    r = C.post("/cc/api/lai/persona", json={"about": "Я Дима, монтажёр. " * 200, "style": "коротко"}).get_json()
    assert len(r["persona"]["about"]) <= lai.PERSONA_MAX and r["persona"]["style"] == "коротко"
    assert C.get("/cc/api/lai/persona").get_json()["persona"]["style"] == "коротко"
    r = C.post("/cc/api/lai/memory", json={"add": "Мой кот — Барсик"}).get_json()
    assert r["ok"] and r["facts"][0]["text"] == "Мой кот — Барсик"
    C.post("/cc/api/lai/memory", json={"add": "мой кот — барсик"})                      # dedupe (case)
    assert len(lai.facts()) == 1
    fid = lai.facts()[0]["id"]
    C.post("/cc/api/lai/memory", json={"edit": fid, "text": "Мой кот — Барсик, рыжий"})
    assert lai.facts()[0]["text"].endswith("рыжий")
    assert not C.post("/cc/api/lai/memory", json={"add": "   "}).get_json()["ok"]
    for i in range(250):                                                                  # caps on disk and in the prompt
        lai.remember(f"Факт номер {i}: " + "x" * 400)
    assert len(lai.facts()) <= lai.FACTS_MAX and all(len(f["text"]) <= lai.FACT_MAX for f in lai.facts())
    rel = lai.relevant_facts("как зовут кота")
    assert sum(len(f["text"]) for f in rel) <= lai.FACTS_PROMPT_CHARS and len(rel) <= lai.FACTS_PROMPT
    assert lai.forget("Факт номер") >= 1 and not any(f["text"].startswith("Факт номер") for f in lai.facts())
    lai.remember("Мой кот — Барсик, рыжий")                                             # the oldest fell off at FACTS_MAX
    pb = lai.prompt_block("как зовут моего кота?")
    assert "Барсик" in pb and "коротко" in pb and len(pb) < 6000, len(pb)
    assert C.post("/cc/api/lai/memory", json={"delete": lai.facts()[0]["id"]}).get_json()["facts"] == []
    print("persona + memory ok")


def test_remember_then_recall():
    T._fake_model()
    work = str(Path.home())
    C.post("/cc/api/settings", json={"engine": "local", "plain": True})
    m = T.Mock([H("commentary", json.dumps({"fact": "Любимый кодек — ProRes 422 HQ"}), "remember"),
                H("final", "Запомнил: **ProRes 422 HQ**.")])
    c1 = T._new_local_chat("Запомни: мой любимый кодек ProRes 422 HQ", work)
    out = local_agent.run_local_turn(c1["id"], url_for=lambda k: m.url)
    assert "ProRes" in out and any("ProRes 422 HQ" in f["text"] for f in lai.facts())
    # a new chat: the fact is injected into the system prompt, and search_chats/read_chat find chat 1
    m2 = T.Mock([H("commentary", json.dumps({"query": "кодек ProRes"}), "search_chats"),
                 H("commentary", json.dumps({"id": c1["id"]}), "read_chat"),
                 H("final", "- ProRes 422 HQ\n- из чата")])
    c2 = T._new_local_chat("Какой у меня любимый кодек?", work)
    local_agent.run_local_turn(c2["id"], url_for=lambda k: m2.url)
    msgs = m2.requests[-1]["messages"]
    assert "ProRes 422 HQ" in msgs[0]["content"] and "remember" in json.dumps(m2.requests[0]["tools"])
    tools = [x for x in msgs if x["role"] == "tool"]
    assert c1["id"] in tools[0]["content"] and "LAI" in tools[0]["content"], tools[0]
    assert c2["id"] not in tools[0]["content"]                                            # not the current chat
    assert "Запомни" in tools[1]["content"]
    print("remember/recall ok")


def test_project_engines():
    root = Path(tempfile.mkdtemp(prefix="proj"))
    r1 = C.post("/cc/api/project", json={"path": str(root), "engine": "local"}).get_json()
    assert r1["ok"] and r1["project"]["engine"] == "local"
    r2 = C.post("/cc/api/project", json={"path": str(root), "engine": "claude"}).get_json()    # same folder, other engine
    assert r2["ok"] and r2["project"]["engine"] == "claude"
    assert not C.post("/cc/api/project", json={"path": str(root), "engine": "local"}).get_json()["ok"]
    print("project engines ok")


def test_rules_and_compaction():
    T._fake_model()
    work = str(Path.home())
    tpl = Path(work) / "template.md"
    tpl.write_text("# Шаблон рилса\nХук → 3 тезиса → CTA\n")
    m = T.Mock([H("final", "Ок.")])
    c = T._new_local_chat("Начнём мастерскую шаблонов", work)
    local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    r = C.post(f"/cc/api/chat/{c['id']}/rules", json={"text": "Тон дерзкий. " * 400, "files": [str(tpl), str(tpl)]}).get_json()
    assert r["ok"] and len(r["rules"]["text"]) <= cc.RULES_MAX and r["rules"]["files"] == [str(tpl)]
    r = C.post(f"/cc/api/chat/{c['id']}/rules", json={"text": "Тон дерзкий, без эмодзи."}).get_json()
    assert r["rules"]["files"] == [str(tpl)]                                               # files kept when only text changes
    # the model updates the rules (user-visible note); the next request sees them right after the system prompt
    (Path(work) / "example.txt").write_text("пример")
    m.script = [H("commentary", json.dumps({"text": "Тон дерзкий, без эмодзи. Таймкоды 00:00.", "note": "таймкоды 00:00",
                                            "files": ["example.txt", str(tpl)]}), "update_chat_rules"), H("final", "Готово.")]
    C.post("/cc/api/send", json={"text": "закрепи формат таймкодов 00:00", "chat": c["id"]})
    local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    ch = cc._chat(cc.load(), c["id"])
    assert ch["rules"]["text"].endswith("Таймкоды 00:00.") and ch["rules"]["files"] == [str(tpl), str(Path(work) / "example.txt")]
    spec = next(t for t in m.requests[0]["tools"] if t["function"]["name"] == "update_chat_rules")["function"]
    assert spec["parameters"]["properties"]["files"]["items"] == {"type": "string"} and "САМ" in spec["description"]
    assert "без просьбы" in spec["description"] and "мимоходом" in m.requests[0]["messages"][0]["content"]
    sysc = m.requests[-1]["messages"][0]["content"]
    assert "Правила этого чата" in sysc and "Таймкоды 00:00." in sysc and str(tpl) in sysc
    notes = [x for x in cc.messages(c["id"]) if x["role"] == "note"]
    assert notes and notes[-1]["text"] == "Запомнил правило чата: таймкоды 00:00"
    assert "Запомнил правило" not in lai.read_chat(c["id"])                       # notes aren't history
    # auto-compaction: tiny limit -> older turns folded into a model-written summary, rules + last turns kept
    old_abs = local_agent.COMPACT_ABS
    local_agent.COMPACT_ABS = 500
    try:
        m.script = [H("final", "- Цель: мастерская шаблонов рилсов\n- Тон дерзкий"), H("final", "Сделал третий вариант.")]
        C.post("/cc/api/send", json={"text": "Сделай третий вариант хука " + "подробно " * 60, "chat": c["id"]})
        n0 = len(m.requests)
        local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    finally:
        local_agent.COMPACT_ABS = old_abs
    summ, main = m.requests[n0], m.requests[n0 + 1]
    assert summ["chat_template_kwargs"]["reasoning_effort"] == "low" and "сжимаешь" in summ["messages"][0]["content"]
    assert "Начнём мастерскую" in summ["messages"][1]["content"]
    mm = main["messages"]
    assert "Таймкоды 00:00." in mm[0]["content"]                                          # rules survive the fold
    assert mm[1]["content"].startswith(local_agent.SUMMARY_TAG) and "мастерская шаблонов" in mm[1]["content"]
    assert "Начнём мастерскую" not in json.dumps(mm[1:], ensure_ascii=False).replace(mm[1]["content"], "")
    assert any("закрепи формат" in (x.get("content") or "") for x in mm)                  # the previous turn verbatim
    ui = cc.messages(c["id"])
    assert any(x["role"] == "user" and x["text"].startswith("Начнём") for x in ui)          # the UI keeps everything
    fold = [i for i, x in enumerate(ui) if x.get("kind") == "fold"]
    assert len(fold) == 1 and ui[fold[0] + 1]["text"].startswith("закрепи формат"), [x.get("text", "")[:20] for x in ui]
    assert cc._chat(cc.load(), c["id"])["folds"] == 1
    assert local_agent.est_tokens(mm) < 32768
    print("rules + compaction ok")


def test_persona_tool():
    lai.set_persona("Дмитрий, монтажёр.\nРаботаю в Premiere.", "Коротко, по-русски.")
    T._fake_model()
    m = T.Mock([H("commentary", json.dumps({"field": "style", "text": "Коротко, по-русски.\nТаймкоды — [ММ:СС].",
                                            "note": "таймкоды в формате [ММ:СС]"}), "update_persona"),
                H("final", "Ок, [01:30].")])
    c = T._new_local_chat("Мне удобнее, когда таймкоды в формате [ММ:СС], отвечай мне так везде", str(Path.home()))
    local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    assert "update_persona" in m.requests[0]["messages"][0]["content"] and "похоже, есть долгое и общее" in m.requests[0]["messages"][0]["content"]
    assert "Про последнее сообщение" not in m.requests[-1]["messages"][0]["content"]          # saved -> hint dropped
    p = lai.persona()
    assert p["style"] == "Коротко, по-русски.\nТаймкоды — [ММ:СС]." and p["about"].startswith("Дмитрий")
    note = [x for x in cc.messages(c["id"]) if x.get("kind") == "persona"][-1]
    assert note["text"] == "Обновил персонализацию: таймкоды в формате [ММ:СС]" and note["undo"]
    # never wipes: a short «new bit» is appended, duplicates dropped, the limit is enforced without saving
    lai.update_persona("about", "Клиент — Максим.")
    assert lai.persona()["about"] == "Дмитрий, монтажёр.\nРаботаю в Premiere.\nКлиент — Максим."
    try:
        lai.update_persona("about", "Работаю в Premiere.")
        raise AssertionError
    except ValueError as e:
        assert "ничего нового" in str(e)
    try:
        lai.update_persona("about", lai.persona()["about"] + "\n" + "очень длинно " * 200)
        raise AssertionError
    except ValueError as e:
        assert "лимит" in str(e)
    assert "Клиент — Максим." in lai.persona()["about"] and len(lai.persona()["about"]) < lai.PERSONA_MAX
    assert "Не обновил" in local_agent.run_tool("update_persona", {"field": "bad", "text": "x"}, str(Path.home()), c["id"])
    # undo from the chat note restores the previous style and marks the note
    r = C.post("/cc/api/lai/persona/undo", json={"id": note["undo"], "chat": c["id"], "msg": note["id"]}).get_json()
    assert r["ok"] and r["persona"]["style"] == "Коротко, по-русски." and r["persona"]["about"].endswith("Максим.")
    assert next(x for x in r["messages"] if x["id"] == note["id"])["undone"]
    # history: last 10, kept across the gear panel's save
    for i in range(15):
        lai.update_persona("about", lai.persona()["about"] + f"\nФакт {i}.")
    raw = json.loads(lai.PERSONA.read_text())
    assert len(raw["history"]) == lai.PERSONA_HISTORY
    C.post("/cc/api/lai/persona", json={"about": raw["about"], "style": "Подробно."})
    raw2 = json.loads(lai.PERSONA.read_text())
    assert raw2["history"][-1]["prev"] == "Коротко, по-русски." and len(raw2["history"]) == lai.PERSONA_HISTORY
    assert not C.post("/cc/api/lai/persona/undo", json={"id": "nope"}).get_json()["ok"]
    print("persona tool ok")


def test_auto_save_fallback():
    """The model answered without saving a lasting rule: one low-effort extraction call saves it (same notes)."""
    lai.set_persona("Дмитрий, монтажёр.", "Коротко.")
    T._fake_model()
    m = T.Mock([H("final", "90 секунд."),
                H("final", json.dumps({"chat_rules": "- Таймкоды в формате [ММ:СС]", "rules_note": "таймкоды [ММ:СС]"}, ensure_ascii=False)),
                H("final", "[02:05]")])
    c = T._new_local_chat("Кстати, в этом чате всегда пиши таймкоды в формате [ММ:СС]. Сколько секунд в полутора минутах?", str(Path.home()))
    out = local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    assert out == "90 секунд." and m.requests[1]["chat_template_kwargs"]["reasoning_effort"] == "low"
    assert "Текущие правила чата" in m.requests[1]["messages"][1]["content"]
    ch = cc._chat(cc.load(), c["id"])
    assert ch["rules"]["text"] == "- Таймкоды в формате [ММ:СС]"
    assert [x["text"] for x in cc.messages(c["id"]) if x["role"] == "note"] == ["Запомнил правило чата: таймкоды [ММ:СС]"]
    C.post("/cc/api/send", json={"text": "А 2 минуты 5 секунд?", "chat": c["id"]})
    local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    assert "Таймкоды в формате [ММ:СС]" in m.requests[2]["messages"][0]["content"] and len(m.requests) == 3   # no extra call
    # persona fallback appends only the new line
    m.script = [H("final", "Понял."), H("final", json.dumps({"persona_field": "about", "persona_add": "Работаю в DaVinci Resolve.",
                                                             "persona_note": "работаю в Resolve"}, ensure_ascii=False))]
    C.post("/cc/api/send", json={"text": "Кстати, я работаю в DaVinci Resolve", "chat": c["id"]})
    local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
    assert lai.persona()["about"] == "Дмитрий, монтажёр.\nРаботаю в DaVinci Resolve." and lai.persona()["style"] == "Коротко."
    assert cc.messages(c["id"])[-2]["kind"] == "persona"
    print("auto-save fallback ok")


def _hit_limit(c, m):
    try:
        local_agent.run_local_turn(c["id"], url_for=lambda k: m.url)
        raise AssertionError("no limit")
    except local_agent.StepLimit as e:
        assert str(e) == f"Лимит {local_agent.MAX_STEPS} шагов исчерпан"
        cc._update_chat(c["id"], lambda x: x.update(status="error", status_text=str(e), limit_hit=True))   # = go_local


def test_step_limit_continue():
    assert local_agent.MAX_STEPS == 100
    T._fake_model()
    old = local_agent.MAX_STEPS
    local_agent.MAX_STEPS = 3
    try:
        todos = [{"content": "Шаг 1", "activeForm": "Делает", "status": "in_progress"}]
        m = T.Mock([H("commentary", json.dumps({"todos": todos}), "todo_write"),
                    H("commentary", "{}", "list_dir"), H("commentary", json.dumps({"command": "echo один"}), "bash")])
        c = T._new_local_chat("Сделай длинную задачу", str(Path.home()))
        _hit_limit(c, m)
        ch = cc._chat(cc.load(), c["id"])
        assert ch["limit_hit"] and len(ch["run"]["todos"]) == 1
        # «Продолжить»: same history, explicit go-on, fresh budget; the plan stays on screen
        r = C.post(f"/cc/api/chat/{c['id']}/continue", json={}).get_json()
        assert r["ok"] and r["messages"][-1]["kind"] == "continue" and r["chat"]["pending"] == r["messages"][-1]["id"]
        m.script = [H("commentary", json.dumps({"command": "echo два"}), "bash"), H("final", "Готово.")]
        n0 = len(m.requests)
        assert local_agent.run_local_turn(c["id"], url_for=lambda k: m.url) == "Готово."
        sent = m.requests[n0]["messages"]
        tools = [x for x in sent if x["role"] == "tool"]
        assert [x["name"] for x in tools] == ["todo_write", "list_dir", "bash"] and "один" in tools[-1]["content"]
        assert sent[-1]["content"] == local_agent.CONTINUE_PROMPT
        assert sum(1 for x in sent if x["role"] == "user" and x["content"] == "Сделай длинную задачу") == 1
        ch = cc._chat(cc.load(), c["id"])
        assert ch["status"] == "done" and "limit_hit" not in ch and len(ch["run"]["todos"]) == 1
        assert not C.post(f"/cc/api/chat/{c['id']}/continue", json={}).get_json()["ok"]          # nothing to continue now
        # typing «продолжай» after a limit does the same
        m.script = [H("commentary", "{}", "list_dir")] * 3
        C.post("/cc/api/send", json={"text": "Ещё одна длинная", "chat": c["id"]})
        _hit_limit(c, m)
        r = C.post("/cc/api/send", json={"text": "Продолжай!", "chat": c["id"]}).get_json()
        assert r["messages"][-1]["kind"] == "continue"
        m.script = [H("final", "Доделал.")]
        assert local_agent.run_local_turn(c["id"], url_for=lambda k: m.url) == "Доделал."
        assert m.requests[-1]["messages"][-1]["content"] == local_agent.CONTINUE_PROMPT
        # an ordinary message after a limit stays ordinary
        C.post("/cc/api/send", json={"text": "продолжай", "chat": c["id"]})
        assert cc.messages(c["id"])[-1].get("kind") is None
    finally:
        local_agent.MAX_STEPS = old
    print("step limit + continue ok")


def test_rule_hint():
    h = local_agent.save_hint
    assert "update_chat_rules" in h("Кстати, в этом чате всегда пиши таймкоды [ММ:СС]")
    assert h("Сколько от Москвы до Питера?") == "" and h("Сделай рилс про кофе") == ""
    assert "update_persona" in h("Меня зовут Дима, я монтажёр")
    print("hints ok")


def test_dictation():
    from app.ve import dictation_text as d
    assert d("[00:00:00] Привет, как дела\n[00:00:04] второе [1:02] третье") == "Привет, как дела второе третье"
    assert d("[00:00:01.250 -> 00:00:03.900] текст") == "текст" and d("без меток [важно]") == "без меток [важно]"
    print("dictation ok")


def test_qwen():
    cat = local_llm.CATALOG
    assert local_llm.DEFAULT_MODEL == "gpt-oss-20b" and cat["qwen3.6-35b-a3b"]["family"] == "qwen"
    assert local_agent.compact_limit(32768, "qwen3.6-35b-a3b") == 14000 and local_agent.compact_limit(32768, "gpt-oss-20b") == 16000
    T._fake_model("gpt-oss-20b")
    T._fake_model("qwen3.6-35b-a3b")
    models = C.get("/cc/api/state").get_json()["local"]["models"]
    assert {m["key"] for m in models if m["installed"]} >= {"gpt-oss-20b", "qwen3.6-35b-a3b"}
    # Qwen XML fallback parser
    rest, calls = local_agent.parse_qwen_calls('Смотрю.\n<tool_call>\n<function=read_file>\n<parameter=path>\na.txt\n</parameter>\n'
                                              '<parameter=limit>\n5\n</parameter>\n</function>\n</tool_call>')
    assert rest == "Смотрю." and calls[0]["function"] == {"name": "read_file", "arguments": {"path": "a.txt", "limit": 5}}
    # a turn on Qwen: server-split reasoning, OpenAI tool_calls streamed in pieces, enable_thinking by effort
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "note.txt").write_text("секрет 42")
        m = T.Mock([{"reasoning": "Надо прочитать файл.", "tool_calls": [("read_file", {"path": "note.txt"})]},
                    {"reasoning": "Там 42.", "content": "В файле **42**."}])
        c = T._new_local_chat("Что в note.txt?", d)
        C.post("/cc/api/settings", json={"model": "qwen3.6-35b-a3b", "chat": c["id"]})
        C.post("/cc/api/settings", json={"effort": "medium", "chat": c["id"]})
        assert local_agent.run_local_turn(c["id"], url_for=lambda k: m.url) == "В файле **42**."
        b0, b1 = m.requests[0], m.requests[1]
        assert b0["chat_template_kwargs"] == {"enable_thinking": True} and b0["top_k"] == 20
        asst = [x for x in b1["messages"] if x["role"] == "assistant"][-1]
        assert asst["tool_calls"][0]["function"]["arguments"] == {"path": "note.txt"}      # a dict for |items
        assert asst["reasoning_content"] == "Надо прочитать файл." and asst["content"] == "" and "thinking" not in asst
        assert "42" in [x for x in b1["messages"] if x["role"] == "tool"][-1]["content"]
        # low = thinking off; the same chat can go back to gpt-oss (harmony body again)
        C.post("/cc/api/settings", json={"effort": "low", "chat": c["id"]})
        m.script = ["Ок."]
        C.post("/cc/api/send", json={"text": "Коротко", "chat": c["id"]})
        assert local_agent.run_local_turn(c["id"], url_for=lambda k: m.url) == "Ок."
        assert m.requests[-1]["chat_template_kwargs"] == {"enable_thinking": False}
        C.post("/cc/api/settings", json={"model": "gpt-oss-20b", "chat": c["id"]})
        m.script = [H("final", "Снова gpt-oss.")]
        C.post("/cc/api/send", json={"text": "А теперь?", "chat": c["id"]})
        assert local_agent.run_local_turn(c["id"], url_for=lambda k: m.url) == "Снова gpt-oss."
        last = m.requests[-1]
        assert last["chat_template_kwargs"] == {"reasoning_effort": "low"} and "top_k" not in last
        assert cc.load()["settings"]["local_model"] == "gpt-oss-20b"
    print("qwen ok")


def test_task_plan():
    # CC: Claude's TodoWrite -> chat["plan"] (kept after the turn: the pill above the composer)
    chat, run = {"id": "x"}, cc.new_run()
    ev = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "TodoWrite", "input": {"todos": [
        {"content": "Сверстать страницу", "activeForm": "Верстает", "status": "completed"},
        {"content": "Форма", "activeForm": "Делает форму", "status": "in_progress"},
        {"content": "Деплой", "activeForm": "Деплоит", "status": "pending"}]}}]}}
    cc.apply_event(chat, run, ev)
    assert chat["plan"]["pct"] == 33.3 and chat["plan"]["done"] == 1 and chat["plan"]["total"] == 3
    cc.apply_event(chat, run, {"type": "result", "result": "ok"})
    assert chat["plan"]["todos"][1]["status"] == "in_progress"          # the turn ended, the plan stays
    # LAI: todo_write lands in the same place
    T._fake_model()
    todos = [{"content": "Шаг 1", "activeForm": "Делает 1", "status": "completed"},
             {"content": "Шаг 2", "activeForm": "Делает 2", "status": "pending"}]
    m = T.Mock([H("commentary", json.dumps({"todos": todos}), "todo_write"), H("final", "Сделал первый шаг.")])
    c = T._new_local_chat("Сделай простой сайт", str(Path.home()))
    C.post("/cc/api/settings", json={"model": "gpt-oss-20b", "chat": c["id"]})
    assert local_agent.run_local_turn(c["id"], url_for=lambda k: m.url) == "Сделал первый шаг."
    ch = next(x for x in C.get("/cc/api/state").get_json()["chats"] if x["id"] == c["id"])
    assert ch["plan"]["pct"] == 50.0 and [t["text"] for t in ch["plan"]["todos"]] == ["Шаг 1", "Шаг 2"]
    html = (T.ROOT / "app" / "static" / "index.html").read_text()
    js = (T.ROOT / "app" / "static" / "cc.js").read_text()
    assert 'id="cc-task"' in html and "function renderTask" in js and "c.plan" in js
    print("task plan ok")


if __name__ == "__main__":
    test_skills()
    test_persona_memory()
    test_remember_then_recall()
    test_project_engines()
    test_rules_and_compaction()
    test_persona_tool()
    test_auto_save_fallback()
    test_step_limit_continue()
    test_rule_hint()
    test_dictation()
    test_qwen()
    test_task_plan()
    print("all ok")
