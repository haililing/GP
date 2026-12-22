$ErrorActionPreference='Stop'
$env:PYTHONIOENCODING='utf-8'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$recordPath=Join-Path $projectRoot '.local\processes.json'
if (!(Test-Path -LiteralPath $recordPath)) { Write-Output '没有本脚本启动的项目进程记录。'; exit 0 }
$records=Get-Content -Raw -LiteralPath $recordPath | ConvertFrom-Json
$storageRoot=$records | Where-Object { $_.name -eq 'worker' } | Select-Object -First 1 -ExpandProperty storage -ErrorAction SilentlyContinue
if (!$storageRoot) { $storageRoot=Join-Path $projectRoot 'storage' }
$workerStop=Join-Path $storageRoot 'worker.stop'
New-Item -ItemType File -Force -Path $workerStop | Out-Null
# 顺序关键：先停看护，再停 worker。反过来的话，看护会在心跳消失的下一轮把 worker 拉起来，
# Stop 看起来成功了，实际留下一个还在干活的进程。
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*platform_app.supervisor*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue; Write-Output "supervisor 已停止（$($_.ProcessId)）。" }
foreach ($item in ($records | Sort-Object { if($_.name -eq 'worker'){0}else{1} })) {
    $process=Get-Process -Id $item.pid -ErrorAction SilentlyContinue
    if (!$process) { continue }
    # 与 Start.ps1 同一处坑：部分进程读不到 StartTime（属性为 null），
    # 直接 .ToUniversalTime() 会抛"不能对值为 Null 的表达式调用方法"。
    $runningSince=$null
    try { $runningSince=$process.StartTime.ToUniversalTime().Ticks } catch { $runningSince=$null }
    if ($null -eq $runningSince) { Write-Warning "读不到 PID $($item.pid) 的启动时间，当作已被复用，保留。"; continue }
    if ($runningSince -ne ([datetime]$item.started).ToUniversalTime().Ticks) { Write-Warning "PID $($item.pid) 已被复用，保留。"; continue }
    $info=Get-CimInstance Win32_Process -Filter "ProcessId=$($item.pid)"
    if (!$info.CommandLine -or !$info.CommandLine.Contains($projectRoot)) { Write-Warning "无法核实 PID $($item.pid) 属于项目，保留。"; continue }
    if ($item.name -eq 'worker') {
        if ($process.WaitForExit(15000)) { Write-Output 'Worker 已停止并清理浏览器。'; continue }
        Write-Warning 'Worker 正在有界浏览器调用中；请稍后再次运行停止脚本。保留 API 与进程记录。'
        exit 1
    }
    $all=Get-CimInstance Win32_Process
    $pending=@([int]$item.pid)
    $descendants=@()
    while ($pending.Count -gt 0) {
        $parent=$pending[0]
        $pending=@($pending | Select-Object -Skip 1)
        foreach ($child in $all | Where-Object ParentProcessId -eq $parent) {
            $pending += [int]$child.ProcessId
            $descendants += [int]$child.ProcessId
        }
    }
    foreach ($childId in ($descendants | Sort-Object -Descending)) { Stop-Process -Id $childId -ErrorAction SilentlyContinue }
    Stop-Process -Id $item.pid -ErrorAction SilentlyContinue
    Write-Output "$($item.name) 已停止。"
}
Remove-Item -LiteralPath $recordPath
