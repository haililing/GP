<#
.SYNOPSIS
    启动测试平台（API + Worker + 看护三个进程），地址 http://127.0.0.1:5100 。

.DESCRIPTION
    本脚本只是入口：真正的启动逻辑在 scripts\Start.ps1（迁移 → seed → 健康检查 → 记录 pid）。
    单独包一层是为了让"三个文件夹下的五个启动脚本"长得一致，不用记两个不同的用法。

    - 已在 5100 监听：不重复启动，直接返回。
    - -Stop：调用 scripts\Stop.ps1（先停看护再停 Worker，顺序已经写在那边）。
    - -Mode Dev：额外起 Vite 开发服务器（http://127.0.0.1:5180），演示用 Demo 即可。

.EXAMPLE
    .\Start-Platform.ps1
    .\Start-Platform.ps1 -Stop
    .\Start-Platform.ps1 -Mode Dev
#>
param(
    [switch]$Stop,
    [ValidateSet('Demo', 'Dev')][string]$Mode = 'Demo'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot

if ($Stop) {
    & (Join-Path $projectRoot 'scripts\Stop.ps1')
    return
}

$listening = Get-NetTCPConnection -LocalPort 5100 -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Write-Output "平台已在 5100 监听，未重复启动。检查：pwsh -NoProfile -File scripts\Health.ps1"
    return
}

# 启动前先问一句"3306 上是谁的 MySQL"：这台机器还装着禅道自带的 MySQL，两个 my.ini 都写着
# port=3306，重启后禅道先起就会把 IPv4 的 3306 抢走，项目的 MySQL80 只剩 IPv6。
# 那种情况下 Start.ps1 会在 db upgrade 抛一堆 pymysql 堆栈，看起来像密码错了。
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $python) {
    $env:PYTHONIOENCODING = 'utf-8'
    & $python -B (Join-Path $projectRoot 'scripts\check_db.py')
    if ($LASTEXITCODE -ne 0) {
        Write-Output ''
        Write-Output '数据库没就绪，平台没有启动。按上面的提示处理后再双击一次。'
        exit 1
    }
}

& (Join-Path $projectRoot 'scripts\Start.ps1') -Mode $Mode
