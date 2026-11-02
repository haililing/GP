$ErrorActionPreference='Stop'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
& git --version
. (Join-Path $PSScriptRoot 'Toolchain.ps1')
& $script:projectNode --version
Invoke-ProjectNpm --version
& mysql --version
& uv --version
$pythonPath=Join-Path $projectRoot '.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $pythonPath) {
    & $pythonPath --version
    & $pythonPath -m playwright --version
} else { Write-Warning '尚未创建项目 Python 环境。' }
Get-Service MySQL80 | Select-Object Name,Status
