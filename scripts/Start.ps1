param([ValidateSet('Demo','Dev')][string]$Mode = 'Demo')
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$recordPath = Join-Path $projectRoot '.local\processes.json'
if (!(Test-Path -LiteralPath $pythonPath)) { throw '请先运行 scripts/Install.ps1' }
if (Test-Path -LiteralPath $recordPath) {
    $previous = Get-Content -Raw -LiteralPath $recordPath | ConvertFrom-Json
    foreach ($item in $previous) {
        $process = Get-Process -Id $item.pid -ErrorAction SilentlyContinue
        if ($process -and $process.StartTime.ToUniversalTime().Ticks -eq ([datetime]$item.started).ToUniversalTime().Ticks) {
            throw '项目服务仍在运行，请先运行 scripts/Stop.ps1；不会重复启动。'
        }
    }
}
Push-Location $projectRoot
try {
    & $pythonPath -m flask --app run db upgrade
    if ($LASTEXITCODE -ne 0) { throw '数据库迁移失败' }
    & $pythonPath -m scripts.seed
    if ($LASTEXITCODE -ne 0) { throw '安全初始化失败' }
    if (!(Test-Path -LiteralPath (Join-Path $projectRoot 'frontend\dist\index.html'))) { throw '请先运行 scripts/Install.ps1 构建前端' }
    $storageRoot = & $pythonPath -c 'from platform_app.factory import create_app; print(create_app().config["STORAGE_ROOT"])'
    if ($LASTEXITCODE -ne 0 -or !$storageRoot) { throw '无法读取文件存储配置' }
    $storageRoot = [IO.Path]::GetFullPath($storageRoot, $projectRoot)
    $stopFile = Join-Path $storageRoot 'worker.stop'
    if (Test-Path -LiteralPath $stopFile) { Remove-Item -LiteralPath $stopFile }
    New-Item -ItemType Directory -Force -Path (Join-Path $storageRoot 'logs') | Out-Null
    & $pythonPath -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",5100)); s.close()'
    if ($LASTEXITCODE -ne 0) { throw '5100 端口已占用，未启动服务' }
    $launched = @()
    $services = @(@{name='api';entry='run.py'},@{name='worker';entry='worker.py'})
    foreach ($service in $services) {
        $entry = Join-Path $projectRoot $service.entry
        $process = Start-Process -FilePath $pythonPath -ArgumentList @('-u', ('"' + $entry + '"')) -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $storageRoot "logs\$($service.name)-stdout.log") -RedirectStandardError (Join-Path $storageRoot "logs\$($service.name)-stderr.log") -PassThru
        $launched += @{name=$service.name;pid=$process.Id;started=$process.StartTime.ToUniversalTime().ToString('o');storage=$storageRoot}
        $launched | ConvertTo-Json -AsArray | Set-Content -LiteralPath $recordPath -Encoding utf8
    }
    if ($Mode -eq 'Dev') {
        $devScript = Join-Path $PSScriptRoot 'Start-Frontend.ps1'
        $process = Start-Process pwsh -ArgumentList @('-NoProfile','-File',('"'+$devScript+'"')) -WorkingDirectory $projectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $storageRoot 'logs\frontend-stdout.log') -RedirectStandardError (Join-Path $storageRoot 'logs\frontend-stderr.log') -PassThru
        $launched += @{name='frontend';pid=$process.Id;started=$process.StartTime.ToUniversalTime().ToString('o')}
        $launched | ConvertTo-Json -AsArray | Set-Content -LiteralPath $recordPath -Encoding utf8
    }
    $deadline = [datetime]::UtcNow.AddSeconds(30)
    $ready = $false
    while ([datetime]::UtcNow -lt $deadline) {
        foreach ($item in $launched) {
            $process = Get-Process -Id $item.pid -ErrorAction SilentlyContinue
            if (!$process -or $process.StartTime.ToUniversalTime().Ticks -ne ([datetime]$item.started).ToUniversalTime().Ticks) {
                throw "$($item.name) 启动失败；请检查 storage/logs，再运行 scripts/Stop.ps1 清理本项目剩余进程。"
            }
        }
        try {
            $health = (Invoke-RestMethod -Uri 'http://127.0.0.1:5100/api/v1/health' -TimeoutSec 2).data
            $ready = $health.api -and $health.database -and $health.worker
            if ($ready -and $Mode -eq 'Dev') {
                $ready = (Invoke-WebRequest -Uri 'http://127.0.0.1:5180/' -TimeoutSec 2).StatusCode -eq 200
            }
        } catch { $ready = $false }
        if ($ready) { break }
        Start-Sleep -Milliseconds 300
    }
    if (!$ready) { throw '启动等待超时；请检查 storage/logs 和 scripts/Health.ps1；运行 scripts/Stop.ps1 可停止已启动的本项目进程。' }
    Write-Output "API、数据库和 Worker 已就绪。演示地址：http://127.0.0.1:5100；平台账号见 .local/credentials.json。"
    if ($Mode -eq 'Dev') { Write-Output '开发模式前端地址：http://127.0.0.1:5180。' }
    Write-Output '使用 scripts/Health.ps1 检查三个组件。'
} finally { Pop-Location }
