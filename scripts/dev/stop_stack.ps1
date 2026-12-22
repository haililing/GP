# 停止本地全套服务（保留 MySQL 与 Redis 服务）
# 用法：pwsh -NoProfile -File scripts/dev/stop_stack.ps1
#
# 顺序与 scripts/Stop.ps1 一致：看护 → Worker → API，反过来看护会把 Worker 拉起来。
# 2026-12-09 修：Worker 的真实命令行是 `python.exe -u D:\GP-WebAutoTest\worker.py`，
# 旧条件只匹配 `platform_app.worker`，于是「停止」看起来成功、Worker 还在跑，
# 紧接着 Start.ps1 见到 .local/processes.json 里的活 pid 就抛「项目服务仍在运行」。
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$recordPath = Join-Path $projectRoot '.local\processes.json'

Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*platform_app.supervisor*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Write-Output "stop supervisor $($_.ProcessId)" }

Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object {
        $_.CommandLine -like '*platform_app.worker*' -or
        $_.CommandLine -like '*GP-WebAutoTest\worker.py*' -or
        $_.CommandLine -like '*GP-WebAutoTest\run.py*'
    } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Write-Output "stop python $($_.ProcessId)" }

Get-CimInstance Win32_Process -Filter "Name='java.exe'" |
    Where-Object { $_.CommandLine -like '*ruoyi-admin.jar*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Write-Output "stop java $($_.ProcessId)" }

# 前端 dev server：18090=env_a、18093=env_b、18095=env_variant（B 退役后 18080 已不再使用）
foreach ($port in 18090, 18093, 18095) {
    $conn = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    foreach ($c in $conn) {
        Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
        Write-Output "stop node on $port (pid $($c.OwningProcess))"
    }
}

# 进程记录不删，下一次 Start.ps1 会看到「记录里的 pid 已不存在」并正常启动；
# 但记录里若还有活着的 pid，Start 会拒绝启动 —— 这里只在整个平台确实停干净时才删。
if (Test-Path -LiteralPath $recordPath) {
    $alive = @(Get-Content -Raw -LiteralPath $recordPath | ConvertFrom-Json | Where-Object {
        $_.pid -and (Get-Process -Id $_.pid -ErrorAction SilentlyContinue)
    })
    if ($alive.Count -eq 0) {
        Remove-Item -LiteralPath $recordPath -Force
        Write-Output '已清理 .local\processes.json'
    } else {
        Write-Output "注意：$($alive.Count) 个记录进程仍在（$($alive.pid -join ', ')），保留 processes.json"
    }
}

Write-Output '已停止应用进程；MySQL 与 Redis 仍在运行'
