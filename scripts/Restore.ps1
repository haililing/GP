param([Parameter(Mandatory=$true)][string]$Source,[Parameter(Mandatory=$true)][string]$TargetConfig,[Parameter(Mandatory=$true)][string]$Storage)
$ErrorActionPreference='Stop'
$env:PYTHONUTF8='1'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location $projectRoot
try {
    & .venv\Scripts\python.exe -m scripts.recovery restore --source $Source --target-config $TargetConfig --storage $Storage
    if ($LASTEXITCODE -ne 0) { throw '恢复失败；不会清空或覆盖目标。请保留现场并检查校验、空库与授权配置。' }
} finally { Pop-Location }
