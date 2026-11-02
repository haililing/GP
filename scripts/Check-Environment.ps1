$ErrorActionPreference='Stop'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
& git --version
. (Join-Path $PSScriptRoot 'Toolchain.ps1')
& $script:projectNode --version
Invoke-ProjectNpm --version
& mysql --version
& mysqldump --version
& uv --version
$pythonPath=Join-Path $projectRoot '.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $pythonPath) {
    & $pythonPath --version
    & $pythonPath -m playwright --version
    & $pythonPath -c 'from pathlib import Path; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); path=Path(p.chromium.executable_path); p.stop(); print("Chromium installed:", path.is_file()); raise SystemExit(0 if path.is_file() else 1)'
    if ($LASTEXITCODE -ne 0) { throw 'Chromium 文件缺失，请运行 scripts/Install.ps1' }
} else { Write-Warning '尚未创建项目 Python 环境。' }
Get-Service MySQL80 | Select-Object Name,Status
