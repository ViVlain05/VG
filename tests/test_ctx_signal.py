"""Load signal + per-turn cost (2026-12-16): the chat keeps its context size after a turn, «Сжать» (/compact) leaves no
reply bubble and resets the context, and the owner reports the session's running total with the chat id (the hub keeps
only this turn's part). Also the hub's turn_delta itself."""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_local as T  # noqa: E402,F401  (temp HOME)
from app import cc  # noqa: E402


def hub_turn_delta():
    src = (ROOT / "server" / "hub" / "hub.py").read_text(encoding="utf-8-sig")
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "turn_delta")
    ns: dict = {}
    exec(compile(ast.Module([fn], []), "hub", "exec"), ns)
    return ns["turn_delta"]


def test_turn_delta():
    td = hub_turn_delta()
    box: dict = {}
    got = [td(box, "c1", t) for t in (1.04, 1.08, 3.43)]
    assert [round(x, 2) for x in got] == [1.04, 0.04, 2.35], got
    assert round(td(box, "c2", 0.5), 2) == 0.5                     # another chat: its own running total
    assert round(td(box, "c1", 0.3), 2) == 0.3                     # went down = new session in that chat


def test_ctx_kept_and_compact():
    sent = []
    cc.report_spend = lambda cost, started, cid=None: sent.append((cost, cid))
    chat = {"id": "c_x", "engine": "claude", "model": "claude-sonnet-5-5"}
    run = cc.new_run()
    cc.apply_event(chat, run, {"type": "assistant", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 150_000,
                                                                          "output_tokens": 500}, "content": []}})
    fin = cc.apply_event(chat, run, {"type": "result", "session_id": "s1", "total_cost_usd": 2.5, "result": "ok",
                                     "modelUsage": {"m": {"contextWindow": 1_000_000}}})
    assert fin == "ok"
    assert chat["ctx"]["used"] == 150_510 and chat["ctx"]["window"] == 1_000_000, chat["ctx"]
    assert sent == [(2.5, "c_x")], sent
    chat["compacting"] = True
    run = cc.new_run()
    cc.apply_event(chat, run, {"type": "system", "subtype": "compact_boundary", "compact_metadata": {"pre_tokens": 150_510}})
    fin = cc.apply_event(chat, run, {"type": "result", "session_id": "s1", "total_cost_usd": 2.6, "result": "Compacted"})
    assert fin == "", fin                                          # no reply bubble for «Сжать»
    assert chat["ctx"]["used"] == 0 and chat["ctx"]["compacted"] == 150_510, chat["ctx"]
    assert "compacting" not in chat


if __name__ == "__main__":
    test_turn_delta()
    test_ctx_kept_and_compact()
    print("ok")
