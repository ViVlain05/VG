# PyInstaller spec for the Windows build (helpers/build_win.ps1). One VG.exe: Python + VG's packages; the app code
# itself rides along as data (code/) and runs from %APPDATA%\VG\code (launcher/boot.py), so updates can replace it.
# The app package is analysed (to collect every library it imports) but left out of the frozen archive.
import os
from PyInstaller.utils.hooks import collect_submodules, collect_all

CODE = os.environ["VG_CODE"]           # an extracted `git archive` of the commit being built
ICON = os.environ["VG_ICO"]
APP_MODS = ["app"] + ["app." + f[:-3] for f in os.listdir(os.path.join(CODE, "app")) if f.endswith(".py") and f != "__init__.py"]
hidden = APP_MODS + collect_submodules("webview") + ["clr", "flask", "werkzeug", "jinja2", "requests"]
datas, binaries = [(CODE, "code")], []
for pkg in ("webview", "yt_dlp", "certifi"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hidden += h

a = Analysis([os.path.join(CODE, "launcher", "boot.py")], pathex=[CODE], hiddenimports=hidden, datas=datas,
             binaries=binaries, excludes=["tkinter", "test", "unittest", "pydoc_data"])
a.pure = [m for m in a.pure if not (m[0] == "app" or m[0].startswith("app."))]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="VG", icon=ICON, console=False, upx=False,
          runtime_tmpdir=None, version=None)
