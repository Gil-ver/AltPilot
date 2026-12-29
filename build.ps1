# AltPilot 一键打包（onedir，无控制台窗口，自动内置 ffmpeg）
# 用法：powershell -ExecutionPolicy Bypass -File build.ps1
#
# 可选环境变量：
#   ALTPILOT_PY      指定带依赖的 Python（PySide6 / PySide6-Fluent-Widgets / PyInstaller / pillow / pywin32）
#   ALTPILOT_FFMPEG  指定要内置的 ffmpeg.exe（默认找项目根 / vendor / PATH）
$ErrorActionPreference = "Stop"

function Test-Python($exe) {
    if (-not $exe) { return $false }
    try {
        & $exe -c "import PySide6, PyInstaller, PIL, win32com" 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

$py = $env:ALTPILOT_PY
if (-not (Test-Python $py)) {
    $candidates = @(
        (Join-Path $PSScriptRoot ".venv\Scripts\python.exe"),
        "python"
    )
    foreach ($c in $candidates) {
        if (Test-Python $c) { $py = $c; break }
    }
}
if (-not (Test-Python $py)) {
    throw "找不到可用的 Python（需要 PySide6、PySide6-Fluent-Widgets、PyInstaller、pillow、pywin32）。请设置环境变量 ALTPILOT_PY。"
}
Write-Output "== 使用 Python：$py =="

Write-Output "== 1/4 生成 app.ico =="
& $py make_ico.py
if ($LASTEXITCODE -ne 0) { throw "生成 ico 失败" }

Write-Output "== 2/4 PyInstaller 打包 =="
& $py -m PyInstaller --noconfirm --clean AltPilot.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

Write-Output "== 3/4 内置 ffmpeg =="
$ff = $env:ALTPILOT_FFMPEG
if ($ff -and -not (Test-Path -LiteralPath $ff)) { $ff = $null }
$candidates = @(
    (Join-Path $PSScriptRoot "ffmpeg.exe"),
    (Join-Path $PSScriptRoot "vendor\ffmpeg.exe")
)
foreach ($c in $candidates) {
    if (-not $ff -and (Test-Path -LiteralPath $c)) { $ff = $c }
}
if (-not $ff) {
    $cmd = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
    if ($cmd) { $ff = $cmd.Source }
}
$full = Join-Path $PSScriptRoot "dist\AltPilot"
if ($ff) {
    Copy-Item -LiteralPath $ff -Destination (Join-Path $full "ffmpeg.exe") -Force
    $lic = Join-Path (Split-Path (Split-Path $ff -Parent) -Parent) "LICENSE"
    if (Test-Path -LiteralPath $lic) {
        Copy-Item -LiteralPath $lic -Destination (Join-Path $full "ffmpeg-LICENSE.txt") -Force
    }
    Write-Output "  已内置：$ff"
} else {
    Write-Warning "未找到 ffmpeg.exe，发行包将不带内置 ffmpeg（设置里仍可手动指定）"
}

Write-Output ""
Write-Output "== 4/4 完成 =="
Write-Output "  $full\AltPilot.exe"
Write-Output "分发：把 dist\AltPilot 整个文件夹压成 zip（ffmpeg.exe 已在根目录）。"
