"""The model picker follows Anthropic's list (app/cc_models.py). No network."""
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ["HOME"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import cc, cc_models, hub  # noqa: E402

assert str(cc.CC).startswith(TMP)
row = lambda i, n, c=1_000_000: {"id": i, "name": n, "ctx": c}
LIVE = [row("claude-sonnet-5-6", "Claude Sonnet 5.6"), row("claude-opus-5-6", "Claude Opus 5.6"), row("claude-fable-5-2", "Claude Fable 5.2"),
        row("claude-haiku-5-5", "Claude Haiku 5.5"), row("claude-sonnet-5-5", "Claude Sonnet 5.5"), row("claude-opus-5-5", "Claude Opus 5.5"),
        row("claude-opus-5", "Claude Opus 5"), row("claude-opus-4-8", "Claude Opus 4.8"), row("claude-opus-4-7", "Claude Opus 4.7"),
        row("claude-opus-4-6", "Claude Opus 4.6"), row("claude-opus-4-5-20251101", "Claude Opus 4.5", 200000)]


def test_new_ones_appear():
    cc.set_models(LIVE)
    assert cc.MODELS == tuple(k for k, _, _ in cc.BASE_MODELS)                      # nothing old, no haiku, no snapshots
    cc.set_models(LIVE + [row("claude-opus-6", "Claude Opus 6", 2_000_000), row("claude-saga-1", "Claude Saga 1")])
    assert [m[1] for m in cc.MODEL_LIST] == ["Sonnet 5.6", "Sonnet 5.5", "Opus 6", "Opus 5.6", "Opus 5.5", "Opus 4.8", "Opus 4.6", "Saga 1", "Fable 5.2"]
    assert cc.CTX_WINDOW["claude-opus-6"] == 2_000_000
    assert "claude-opus-6" in cc.build_command({"model": "claude-opus-6"})[0]
    cc.set_models([r for r in LIVE if r["id"] != "claude-opus-4-6"])                # retired -> gone, a chat on it moves on
    assert "claude-opus-4-6" not in cc.MODELS and cc.norm_model("claude-opus-4-6") == "claude-opus-5-6"
    cc.set_models([])                                                               # no answer -> what the code knows
    assert cc.MODELS == tuple(k for k, _, _ in cc.BASE_MODELS)


def test_refresh_keeps_and_survives():
    hub_models, hub.models = hub.models, lambda: LIVE + [row("claude-opus-6", "Claude Opus 6")]
    try:
        assert cc_models.refresh() and "claude-opus-6" in cc.MODELS
        cc.set_models([])
        cc_models.load_cached()                                                     # the next start, before the server answers
        assert "claude-opus-6" in cc.MODELS

        def down():
            raise hub.HubError("нет связи")
        hub.models = down
        assert cc_models.refresh() is False and "claude-opus-6" in cc.MODELS
    finally:
        hub.models = hub_models
        cc.set_models([])


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)