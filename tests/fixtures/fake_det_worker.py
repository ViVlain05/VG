"""Stand-in for app/det_worker.py (same protocol, no MLX). $HOME/fake_det.json: {"crash": false, "fail": false, "load_s": 0}."""
import json, os, sys, time
cfgp = os.path.join(os.environ["HOME"], "fake_det.json")
cfg = lambda: json.load(open(cfgp)) if os.path.exists(cfgp) else {}  # noqa: E731
time.sleep(cfg().get("load_s", 0))
print(json.dumps({"ev": "ready", "load_s": 0.1}), flush=True)
for line in sys.stdin:
    job = json.loads(line)
    c = cfg()
    if c.get("crash"):
        sys.exit(3)
    if c.get("fail"):
        print(json.dumps({"ev": "error", "id": job["id"], "error": "boom"}), flush=True)
        continue
    print(json.dumps({"ev": "result", "id": job["id"], "w": 1368, "h": 768, "dt": 0.01,
                      "objects": [{"label": "microphone", "box": [0.61, 0.29, 0.95, 0.51]},
                                  {"label": "table", "box": [0.0, 0.55, 1.0, 1.0]}]}), flush=True)
