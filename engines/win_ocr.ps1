# VG TR (2026-12-09): Windows' built-in OCR (Windows.Media.Ocr) -> JSON {w, h, results: {ru|en: [{text, x, y, w, h}]}} in pixels.
param([string]$Path)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
[void][Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
[void][Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Path)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

# every installed engine of ru / en: app/tr.py picks the better reading per line (the Russian engine garbles English)
$out = @{}
foreach ($tag in @("ru", "en-US", "en")) {
  $l = New-Object Windows.Globalization.Language $tag
  if (-not [Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($l)) { continue }
  $key = $tag.Substring(0, 2)
  if ($out.ContainsKey($key)) { continue }
  $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($l)
  if (-not $eng) { continue }
  $res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
  $lines = @()
  foreach ($ln in $res.Lines) {
    $x1 = 1e9; $y1 = 1e9; $x2 = 0; $y2 = 0
    foreach ($w in $ln.Words) {
      $r = $w.BoundingRect
      $x1 = [Math]::Min($x1, $r.X); $y1 = [Math]::Min($y1, $r.Y)
      $x2 = [Math]::Max($x2, $r.X + $r.Width); $y2 = [Math]::Max($y2, $r.Y + $r.Height)
    }
    $lines += @{ text = $ln.Text; x = $x1; y = $y1; w = $x2 - $x1; h = $y2 - $y1 }
  }
  $out[$key] = $lines
}
if ($out.Count -eq 0) {
  $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
  if ($eng) {
    $res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $out["xx"] = @($res.Lines | ForEach-Object { $ws = @($_.Words); $r0 = $ws[0].BoundingRect; $r1 = $ws[-1].BoundingRect
      @{ text = $_.Text; x = $r0.X; y = [Math]::Min($r0.Y, $r1.Y); w = $r1.X + $r1.Width - $r0.X; h = [Math]::Max($r0.Height, $r1.Height) } })
  }
}
@{ w = $bmp.PixelWidth; h = $bmp.PixelHeight; results = $out } | ConvertTo-Json -Depth 5 -Compress