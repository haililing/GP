# 重新部署 A 后端：停 18092 → 打包 → 起 18092（前端已在 18090 时自动跳过）
#
# 从 .local/aredesign/tools/ 移到 scripts/a/：路径全部按脚本位置推导，
# build_be.ps1 从同目录调用，不再写死 D:\GP-WebAutoTest。
#
# 用法：
#   pwsh -NoProfile -File scripts\a\redeploy_be.ps1
#   pwsh -NoProfile -File scripts\a\redeploy_be.ps1 -NoBuild   # 只重启，不打包
param([switch]$NoBuild, [string]$EnvCode = "env_a", [string]$Xmx = "640m")

$ErrorActionPreference = 'Stop'
$platformRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path

$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*server.port=18092*' }
foreach ($p in $procs) {
    Write-Output "stop backend pid=$($p.ProcessId)"
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 3

if (-not $NoBuild) {
    & (Join-Path $PSScriptRoot 'build_be.ps1') -Goals package -Offline | Out-Null
    $log = Get-Content (Join-Path $platformRoot '.local\aredesign\logs\mvn-last.log') -Tail 40
    if (-not ($log -match 'BUILD SUCCESS')) {
        Write-Output 'PACKAGE FAILED'
        $log | Select-Object -Last 20 | ForEach-Object { Write-Output $_ }
        exit 1
    }
    Write-Output 'package ok'
}

Push-Location $platformRoot
try {
    .\.venv\Scripts\python.exe -B scripts\env\start_sut.py --env $EnvCode --xmx $Xmx
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
Write-Output "START_EXIT=$code"
