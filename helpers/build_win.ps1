# Windows build: VG.exe (x64, one file). Run on a Windows machine with an x64 Python 3.12 venv that has
# pyinstaller flask requests pywebview yt-dlp mutagen pycryptodomex brotli websockets certifi pillow:
#   powershell -ExecutionPolicy Bypass -File helpers\build_win.ps1 -Py C:\vgwin\x64\Scripts\python.exe -Tar code.tar
# -Tar: `git archive HEAD VERSION app engines launcher/boot.py bundle/icon_1024.png` of the commit to ship.
param([string]$Py = "C:\vgwin\x64\Scripts\python.exe", [Parameter(Mandatory = $true)][string]$Tar,
      [string]$Out = "C:\vgwin\out")
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$work = "C:\vgwin\build"
Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$work\code", $Out | Out-Null
tar -xf $Tar -C "$work\code"
Get-Date -Format "yyyyMMddHHmm" | Set-Content -Encoding ascii "$work\code\BUILD"
$ico = "$work\VG.ico"
& $Py -c "from PIL import Image; Image.open(r'$work\code\bundle\icon_1024.png').save(r'$ico', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])"
$env:VG_CODE = "$work\code"; $env:VG_ICO = $ico
$env:APPDATA = "$work\appdata"     # importing the app while analysing it must not create this machine's VG data
& $Py -m PyInstaller --noconfirm --clean --distpath $Out --workpath "$work\pyi" "$here\vg_win.spec"
$v = (Get-Content "$work\code\VERSION").Trim()
Move-Item -Force "$Out\VG.exe" "$Out\VG-$v.exe"
Get-Item "$Out\VG-$v.exe" | Select-Object Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB) } }
