"""Local AI catalog: hardware score, per-model rating, ranking; text tool-call parsing for the new families."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import lai_catalog as LC  # noqa: E402
from app import local_agent as A  # noqa: E402

PCS = {
    "M5 24GB": LC.hardware(False, 24, chip="Apple M5", mem_gbs=40),
    "M4 Max 128GB": LC.hardware(False, 128, chip="Apple M4 Max", mem_gbs=60),
    "Air M1 8GB": LC.hardware(False, 8, chip="Apple M1", mem_gbs=30),
    "3070 Ti 8GB + 32GB": LC.hardware(True, 32, 8, "NVIDIA GeForce RTX 3070 Ti", mem_gbs=15),
    "4090 24GB + 64GB": LC.hardware(True, 64, 24, "NVIDIA GeForce RTX 4090", mem_gbs=20),
    "RX 7800 XT 16GB + 32GB": LC.hardware(True, 32, 16, "AMD Radeon RX 7800 XT", mem_gbs=15),
    "office 16GB no GPU": LC.hardware(True, 16, 0, "Intel(R) UHD Graphics", mem_gbs=10),
}


def main():
    assert len(LC.ROWS) >= 40
    assert len(LC.available(False)) >= 30 and len(LC.available(True)) == len(LC.ROWS)
    for name, hw in PCS.items():
        r = LC.rank(hw, 500)
        rec = [x for x in r if x["rec"]]
        print(f"{name}: {hw['score']} баллов ->", ", ".join(f"{x['label']} {x['match']} ({x['note']})" for x in rec))
        assert 1 <= hw["score"] <= 100
        assert len(rec) == 3, name
        assert all(x["fit"] != "no" for x in rec)
    # bigger machines score higher and get bigger models
    assert PCS["Air M1 8GB"]["score"] < PCS["M5 24GB"]["score"] < PCS["M4 Max 128GB"]["score"]
    small = LC.rank(PCS["Air M1 8GB"], 500)
    assert all(x["bytes"] < 6e9 for x in small if x["rec"])
    big = [x for x in LC.rank(PCS["M4 Max 128GB"], 500) if x["rec"]]
    assert any(x["params"] >= 60 for x in big), big
    # the calibrated Mac verdicts stay: gpt-oss-20b easy, Qwen 35B tight on the 24 GB M5
    m5 = {x["key"]: x for x in LC.rank(PCS["M5 24GB"], 500)}
    assert m5["gpt-oss-20b"]["fit"] == "easy", m5["gpt-oss-20b"]
    assert m5["qwen3.6-35b-a3b"]["fit"] == "tight", m5["qwen3.6-35b-a3b"]
    assert m5["llama-3.3-70b"]["fit"] == "no"
    # no disk -> no
    assert all(x["fit"] == "no" for x in LC.rank(PCS["M5 24GB"], 1))
    # text tool calls
    c, calls = A.parse_text_calls('ok <tool_call>{"name": "bash", "arguments": {"cmd": "ls"}}</tool_call>')
    assert c == "ok" and calls[0]["function"]["name"] == "bash" and calls[0]["function"]["arguments"] == {"cmd": "ls"}
    c, calls = A.parse_text_calls('[TOOL_CALLS]read_file[ARGS]{"path": "a.txt"}')
    assert calls[0]["function"] == {"name": "read_file", "arguments": {"path": "a.txt"}}
    c, calls = A.parse_text_calls('x[TOOL_CALLS][{"name": "ls", "arguments": {}}]')
    assert c == "x" and calls[0]["function"]["name"] == "ls"
    c, calls = A.parse_text_calls("<tool_call>\n<function=bash>\n<parameter=cmd>\nls\n</parameter>\n</function>\n</tool_call>")
    assert calls[0]["function"]["name"] == "bash"
    assert A.parse_text_calls("plain answer") == ("plain answer", [])
    print("ok")


if __name__ == "__main__":
    main()
