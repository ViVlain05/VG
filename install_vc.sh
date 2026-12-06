#!/bin/bash
# VC (Voice Cleaner) runtime: ~/VG/.venv-vc (Python 3.11) + DeepFilterNet3 + Inworld Voice Isolator v1.
# Safe to re-run. Weights are checksum-verified.  Use --remove to delete the VC venv, weights and their caches only.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
PY="${VG_PY:-}"
[ -n "$PY" ] && [ -x "$PY" ] || PY="$HERE/.venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
if [ "${1:-}" = "--remove" ] || [ "${1:-}" = "uninstall" ]; then
  exec "$PY" -c "from app import prefs; raise SystemExit(prefs.uninstall_cli())"
fi
exec "$PY" -c "from app import prefs; raise SystemExit(prefs.install_cli())"
