"""One-click UI for Cline + local Qwen3.6-27B: load the model, open Cline, unload when Cline quits.

Used by /Applications/Cline Qwen.app.  Commands:
  (no args)     launch: start the server (dialogs on refusal), open Cline, start the watcher
  --watch       background: wait until Cline.app quits, then stop the model
  --install [dest]  build the .app bundle (default /Applications/Cline Qwen.app)
  --fix-config  write / repair ~/.cline/data/settings/providers.json (keep Cline login)
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cline_model as cm
from ids import (BASE_URL, CONTEXT_WINDOW, MAX_TOKENS,  # noqa: E402
                 PUBLIC_MODEL_ID, PUBLIC_MODEL_NAME)

def _watch() -> Path:
    return cm.STATE.parent / "cline_watch.json"


def _watch_log() -> Path:
    return cm.STATE.parent / "models" / "cline_watch.log"


def _providers() -> Path:
    return Path.home() / ".cline" / "data" / "settings" / "providers.json"


def _template() -> Path:
    return cm.ROOT / "cline" / "providers.json.template"

APP_NAME = "Cline Qwen"
APP_DEST = Path("/Applications") / f"{APP_NAME}.app"
ICON_SRC = Path("/Applications/Cline.app/Contents/Resources/icon.icns")
BUNDLE_ID = "local.vg.cline-qwen"
GRACE_S = 5.0
CLINE_WAIT_S = 90.0

# Test hooks (assign in tests; None = real macOS).
notify_fn = None
dialog_fn = None
open_fn = None
cline_running_fn = None


def _as_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", '" & return & "') + '"'


def osascript(script: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)


def notify(text: str, title: str = APP_NAME) -> None:
    if notify_fn is not None:
        notify_fn(text, title)
        return
    try:
        osascript(f"display notification {_as_str(text)} with title {_as_str(title)}")
    except Exception:  # noqa: BLE001
        pass


def dialog(message: str, buttons: list[str], default: int = 1, title: str = APP_NAME) -> str | None:
    """Show a dialog; return the button label, or None if cancelled/closed."""
    if dialog_fn is not None:
        return dialog_fn(message, buttons, default)
    btn = ", ".join(_as_str(b) for b in buttons)
    script = (
        f"try\n"
        f"  set r to button returned of (display dialog {_as_str(message)} buttons {{{btn}}} "
        f"default button {default} with title {_as_str(title)} with icon caution)\n"
        f"  return r\n"
        f"on error\n  return \"\"\nend try"
    )
    try:
        r = osascript(script)
    except Exception:  # noqa: BLE001
        return None
    b = (r.stdout or "").strip()
    return b or None


def open_cline() -> None:
    if open_fn is not None:
        open_fn()
        return
    cm.open_cline()


def cline_gui_running() -> bool:
    if cline_running_fn is not None:
        return bool(cline_running_fn())
    r = subprocess.run(["pgrep", "-x", "cline-app"], capture_output=True)
    return r.returncode == 0


def _models() -> Path:
    return Path.home() / ".cline" / "data" / "settings" / "models.json"


def _atomic_json(path: Path, data: dict, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.chmod(tmp, mode)
    tmp.replace(path)
    os.chmod(path, mode)


def ensure_models_config() -> dict:
    """Replace the OpenAI Compatible model list with only the local Qwen (drop gpt-4o / cloud names).

    Cline 0.0.51 reads ~/.cline/data/settings/models.json at startup and registers it with
    source=file, which overrides the built-in catalog default (defaultModelId gpt-4o).
    """
    path = _models()
    data: dict = {"version": 1, "providers": {}}
    if path.exists():
        try:
            raw = json.loads(path.read_text())
            if isinstance(raw, dict):
                data = raw
        except Exception:  # noqa: BLE001
            data = {"version": 1, "providers": {}}
    data.setdefault("version", 1)
    data.setdefault("providers", {})
    data["providers"]["openai-compatible"] = {
        "provider": {
            "name": "OpenAI Compatible",
            "baseUrl": BASE_URL,
            "defaultModelId": PUBLIC_MODEL_ID,
            "protocol": "openai-chat",
            "client": "openai-compatible",
            "capabilities": ["streaming", "tools"],
        },
        "models": {
            PUBLIC_MODEL_ID: {
                "id": PUBLIC_MODEL_ID,
                "name": PUBLIC_MODEL_NAME,
                "contextWindow": CONTEXT_WINDOW,
                "maxTokens": MAX_TOKENS,
                "capabilities": ["streaming", "tools"],
            }
        },
        "discoveredModelIds": [PUBLIC_MODEL_ID],
    }
    _atomic_json(path, data, 0o644)
    return data


def ensure_provider_config() -> dict:
    """Make OpenAI Compatible + local Qwen the selected provider, without dropping a Cline login."""
    tmpl = json.loads(_template().read_text())
    oc_tmpl = tmpl["providers"]["openai-compatible"]
    data: dict = {}
    if _providers().exists():
        try:
            data = json.loads(_providers().read_text())
            if not isinstance(data, dict):
                data = {}
        except Exception:  # noqa: BLE001
            data = {}
    data.setdefault("version", tmpl.get("version", 1))
    data.setdefault("providers", {})
    if "modes" not in data:
        data["modes"] = tmpl.get("modes", {})
    old = data["providers"].get("openai-compatible") or {}
    old_settings = dict(old.get("settings") or {})
    settings = {**old_settings, **oc_tmpl["settings"]}
    settings["model"] = PUBLIC_MODEL_ID
    settings["baseUrl"] = BASE_URL
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    data["providers"]["openai-compatible"] = {
        **old,
        "settings": settings,
        "updatedAt": now,
        "tokenSource": "manual",
    }
    data["lastUsedProvider"] = "openai-compatible"
    _atomic_json(_providers(), data, 0o600)
    ensure_models_config()
    return data


def watcher_alive() -> bool:
    try:
        s = json.loads(_watch().read_text())
        os.kill(int(s["pid"]), 0)
        return True
    except Exception:  # noqa: BLE001
        return False


def start_watcher() -> None:
    if watcher_alive():
        return
    _watch_log().parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--watch"],
        stdin=subprocess.DEVNULL,
        stdout=open(_watch_log(), "ab"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=dict(os.environ),
    )
    _watch().write_text(json.dumps({"pid": proc.pid, "started": time.time()}))


def cmd_watch() -> int:
    """Wait until the Cline GUI has appeared and then quit; then unload the model."""
    _watch().write_text(json.dumps({"pid": os.getpid(), "started": time.time()}))
    t0 = time.time()
    while time.time() - t0 < CLINE_WAIT_S and not cline_gui_running():
        time.sleep(0.4)
    if not cline_gui_running():
        print("Cline не запустился — модель оставлю, она сама выгрузится после простоя", flush=True)
        return 0
    while True:
        if not cline_gui_running():
            time.sleep(GRACE_S)
            if not cline_gui_running():
                break
        time.sleep(1.0)
    if cm.lease_alive("qwenchat"):                       # Qwen Chat is open and uses the same server: it unloads on its own quit
        print("Cline закрыт, но Qwen Chat ещё открыт — модель оставляю", flush=True)
        return 0
    print("Cline закрыт — выгружаю модель", flush=True)
    return cm.cmd_stop()


def _launch_start(force: bool) -> int:
    argv = ["--force"] if force else []
    return cm.cmd_start(argv)


def cmd_launch() -> int:
    try:
        ensure_provider_config()
    except Exception as e:  # noqa: BLE001
        dialog(f"Не удалось записать настройки Cline:\n{e}", ["OK"])
        return 1
    if cm.state() and cm.healthy():
        notify("Модель уже запущена — открываю Cline")
        open_cline()
        start_watcher()
        return 0
    notify("Загружаю модель Qwen3.6-27B… обычно 1–3 минуты")
    code = _launch_start(force=False)
    if code != 0 and cm.REFUSAL:
        kind, msg = cm.REFUSAL
        if kind == "memory":
            btn = dialog(msg, ["Отмена", "Всё равно запустить"], default=1)
            if btn == "Всё равно запустить":
                notify("Загружаю модель с --force (Mac может свопить)…")
                code = _launch_start(force=True)
            else:
                return 2
        else:
            dialog(msg, ["OK"])
            return code
    if code != 0:
        if not cm.REFUSAL:
            dialog("Не удалось запустить модель. См. журнал cline_server.log.", ["OK"])
        return code
    notify("Готово — открываю Cline")
    open_cline()
    start_watcher()
    return 0


def cmd_install(dest: Path | None = None, icon: Path | None = None) -> int:
    dest = Path(dest) if dest else APP_DEST
    icon = Path(icon) if icon else ICON_SRC
    exe_dir = dest / "Contents" / "MacOS"
    res_dir = dest / "Contents" / "Resources"
    exe_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)
    script = """#!/bin/bash
# Launcher for Cline Qwen — no Terminal window. Do not edit Cline.app / VG.app.
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
PY="$HOME/VG/.venv/bin/python"
APP="$HOME/VG/cline/cline_app.py"
if [ ! -x "$PY" ] || [ ! -f "$APP" ]; then
  /usr/bin/osascript -e 'display dialog "Не найден ~/VG/cline/cline_app.py или Python в ~/VG/.venv. Проверь, что VG установлен." buttons {"OK"} with title "Cline Qwen" with icon caution'
  exit 1
fi
exec "$PY" "$APP" "$@"
"""
    exe = exe_dir / APP_NAME
    exe.write_text(script)
    os.chmod(exe, 0o755)
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key><string>ru</string>
  <key>CFBundleDisplayName</key><string>{APP_NAME}</string>
  <key>CFBundleExecutable</key><string>{APP_NAME}</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundleIdentifier</key><string>{BUNDLE_ID}</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>{APP_NAME}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSSupportsAutomaticTermination</key><false/>
</dict>
</plist>
"""
    (dest / "Contents" / "Info.plist").write_text(plist)
    icns = res_dir / "icon.icns"
    if icon.is_file():
        icns.write_bytes(icon.read_bytes())
    elif not icns.is_file():
        icns.write_bytes(b"")
    try:
        subprocess.run(["xattr", "-cr", str(dest)], capture_output=True)
    except Exception:  # noqa: BLE001
        pass
    # Ad-hoc sign the wrapper only; never touch Cline.app or VG.app.
    try:
        subprocess.run(["codesign", "--force", "--deep", "-s", "-", str(dest)],
                       capture_output=True, text=True, timeout=60)
    except Exception:  # noqa: BLE001
        pass
    try:
        ls = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
        if Path(ls).exists():
            subprocess.run([ls, "-f", str(dest)], capture_output=True, timeout=30)
    except Exception:  # noqa: BLE001
        pass
    print(f"installed {dest}")
    return 0


def main() -> int:
    args = sys.argv[1:]
    try:
        if args[:1] == ["--watch"]:
            return cmd_watch()
        if args[:1] == ["--install"]:
            dest = Path(args[1]) if len(args) > 1 else None
            icon = Path(args[3]) if len(args) > 3 and args[2] == "--icon" else None
            return cmd_install(dest, icon)
        if args[:1] == ["--fix-config"]:
            d = ensure_provider_config()
            m = ensure_models_config()
            oc = ((m.get("providers") or {}).get("openai-compatible") or {})
            print(json.dumps({"lastUsedProvider": d.get("lastUsedProvider"),
                              "providers": list((d.get("providers") or {}).keys()),
                              "models": list((oc.get("models") or {}).keys()),
                              "defaultModelId": (oc.get("provider") or {}).get("defaultModelId")}, ensure_ascii=False))
            return 0
        return cmd_launch()
    except Exception as e:  # noqa: BLE001
        try:
            dialog(f"Ошибка Cline Qwen:\n{e}", ["OK"])
        except Exception:
            print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
