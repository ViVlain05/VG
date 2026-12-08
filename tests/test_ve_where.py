"""VE cut: where Claude Code runs (Dima, 2026-12-07) — PC / server / VM / this computer / auto, and the remote call.
Run: .venv/bin/python tests/test_ve_where.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import devices, hub, pc_remote, ve, ve_llm  # noqa: E402

ORIG = [(pc_remote, "configured"), (hub, "connected"), (hub, "cfg"), (hub, "me_cached"), (hub, "turn"),
        (ve_llm, "prlctl"), (ve, "claude_cli"), (devices, "state"), (ve, "settings")]
SAVED = {(m, k): getattr(m, k) for m, k in ORIG}


def restore():
    for (m, k), v in SAVED.items():
        setattr(m, k, v)


def setup(pc=True, pc_free=True, hub_on=False, vm=True, local=False, where="auto"):
    pc_remote.configured = lambda: pc
    hub.connected = lambda: hub_on
    hub.cfg = lambda: {"name": "srv"} if hub_on else {}
    hub.me_cached = lambda: {"online": True}
    ve_llm.prlctl = lambda: "/usr/local/bin/prlctl" if vm else None
    ve.claude_cli = lambda: "/x/claude" if local else None
    devices.state = lambda d, m: {"ok": True, "free": pc_free, "note": ""}
    ve.settings = lambda: {"cut_where": where}
    ve._WHERES[1] = None                     # the 5 s cache


def test_auto_prefers_free_pc():
    setup()
    assert ve.resolve_where() == "pc"


def test_auto_busy_pc_goes_to_vm():
    setup(pc_free=False)
    assert ve.resolve_where() == "vm"


def test_busy_pc_only_option_waits_there():
    setup(pc_free=False, vm=False)
    assert ve.resolve_where() == "pc"


def test_guest_with_server():
    setup(pc=False, hub_on=True, vm=False, local=True)
    keys = [x["key"] for x in ve.cut_wheres()]
    assert keys == ["auto", "hub", "local"], keys
    assert ve.resolve_where() == "hub"


def test_fixed_choice_and_unknown_falls_back():
    setup(where="vm")
    assert ve.resolve_where() == "vm"
    setup(where="hub")                      # not paired: the saved choice is invalid -> auto
    assert ve.cut_where() == "auto"


def test_project_override():
    setup(where="pc")                       # the setting says the PC; this one project goes to the Mac (VM)
    assert ve.resolve_where("vm") == "vm"
    assert ve.resolve_where(None) == "pc"
    assert ve.resolve_where("hub") == "pc"  # unknown place for this device -> the setting


def test_remote_hub_answer():
    setup(pc=False, hub_on=True)
    seen = {}

    def turn(req, timeout):
        seen.update(req)
        yield {"type": "system"}
        yield {"type": "result", "result": '{"segments": [], "notes": "ok"}'}
    hub.turn = turn
    out = ve.claude_remote("hub", "PROMPT", "vecut_1", 60, model="opus", effort="medium")
    assert out.startswith('{"segments"'), out
    assert seen["prompt"] == "PROMPT" and seen["cid"] == "vecut_1" and "-p" in seen["args"]


def test_remote_hub_error():
    setup(pc=False, hub_on=True)
    hub.turn = lambda req, timeout: iter([{"type": "vg_hub_error", "message": "лимит"}])
    try:
        ve.claude_remote("hub", "P", "c", 60)
    except ve_llm.LlmError as e:
        assert "лимит" in str(e)
    else:
        raise AssertionError("no error")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
            finally:
                restore()
            print("ok", name)
