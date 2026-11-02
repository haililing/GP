param([string]$Destination)
$ErrorActionPreference='Stop'
$env:PYTHONUTF8='1'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (!$Destination) { $Destination=Join-Path $projectRoot ('.local\backups\'+(Get-Date -Format 'yyyyMMdd-HHmmss')) }
Push-Location $projectRoot
try {
    & .venv\Scripts\python.exe -m scripts.recovery backup --destination $Destination
    if ($LASTEXITCODE -ne 0) { throw '备份失败；保留现场，请先检查项目已停止且目标目录不存在。' }
} finally { Pop-Location }
