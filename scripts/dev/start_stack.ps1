# 启动本地全部服务：3 套 A 后端（env_a/env_b/env_variant）+ 3 个前端 dev server + 平台 API 与 Worker
# 已在运行的端口会跳过，可重复执行（幂等）
# 用法：pwsh -NoProfile -File scripts/dev/start_stack.ps1
# 注：B 退役后 18082/18080 那套旧实例已删除（2026-12-09），端口表只剩 18090/18092、18093/18094、18095/18096、5100
$ErrorActionPreference = 'Stop'
$root = 'D:\GP-WebAutoTest'
$ruoyi = 'D:\RuoYi-Vue'
$web = 'D:\RuoYi-Vue3'
$java = 'C:\Program Files\Java\jdk-21.0.12.1\bin\java.exe'
$python = "$root\.venv\Scripts\python.exe"
$cfg = Get-Content "$root\.local\env.json" -Raw | ConvertFrom-Json
$pwd = $cfg.mysql.env_password  # 库口令只从 .local 读，不写在脚本里

function Test-Listening($port) {
    return [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
}

$backends = @(
    @{ port = 18092; db = 'ry_asset_env_a'; user = 'gp_env'; pass = $pwd; redis = 1; up = 'uploads_a' },
    @{ port = 18094; db = 'ry_asset_env_b'; user = 'gp_env'; pass = $pwd; redis = 2; up = 'uploads_b' },
    @{ port = 18096; db = 'ry_asset_variant'; user = 'gp_env'; pass = $pwd; redis = 3; up = 'uploads_variant' }
)

foreach ($b in $backends) {
    if (Test-Listening $b.port) { Write-Output "skip backend $($b.port)（已在运行）"; continue }
    $url = "jdbc:mysql://127.0.0.1:3306/$($b.db)?useUnicode=true&characterEncoding=utf8&zeroDateTimeBehavior=convertToNull&useSSL=false&serverTimezone=Asia/Shanghai&allowPublicKeyRetrieval=true"
    Start-Process -FilePath $java -ArgumentList @(
        '-jar', "$ruoyi\ruoyi-admin\target\ruoyi-admin.jar", "--server.port=$($b.port)",
        "--spring.datasource.druid.master.url=$url",
        "--spring.datasource.druid.master.username=$($b.user)",
        "--spring.datasource.druid.master.password=$($b.pass)",
        '--spring.redis.host=127.0.0.1', '--spring.redis.port=6379', "--spring.redis.database=$($b.redis)",
        '--spring.data.redis.host=127.0.0.1', '--spring.data.redis.port=6379', "--spring.data.redis.database=$($b.redis)",
        "--ruoyi.profile=D:/RuoYi-Vue/$($b.up)"
    ) -WorkingDirectory $ruoyi -WindowStyle Hidden
    Write-Output "start backend $($b.port) -> $($b.db)"
}

$frontends = @(
    @{ port = 18090; target = 18092; home = 'asset' },
    @{ port = 18093; target = 18094; home = 'asset' },
    @{ port = 18095; target = 18096; home = 'asset' }
)
foreach ($f in $frontends) {
    if (Test-Listening $f.port) { Write-Output "skip frontend $($f.port)（已在运行）"; continue }
    # VITE_HOME_VIEW 决定首页渲染哪套工作台（同一份前端源码，A 为 asset）
    $cmd = "`$env:VITE_PROXY_TARGET='http://127.0.0.1:$($f.target)'; `$env:VITE_HOME_VIEW='$($f.home)'; npm run dev -- --port $($f.port) --host 127.0.0.1"
    Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-Command', $cmd) `
        -WorkingDirectory $web -WindowStyle Hidden
    Write-Output "start frontend $($f.port) -> $($f.target) home=$($f.home)"
}

if (-not (Test-Listening 5100)) {
    Start-Process -FilePath $python -ArgumentList @('-B', '-u', "$root\run.py") -WorkingDirectory $root -WindowStyle Hidden
    Write-Output 'start platform api :5100'
} else {
    Write-Output 'skip platform api :5100（已在运行）'
}

# Worker 的真实命令行是 `python.exe -u D:\GP-WebAutoTest\worker.py`（scripts/Start.ps1 起的），
# 只匹配 `platform_app.worker` 会判定为"没起"并再拉一个（它随即因 worker.lock 退出，纯噪声）。
$workers = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object {
        $_.CommandLine -like '*platform_app.worker*' -or
        $_.CommandLine -like '*GP-WebAutoTest\worker.py*'
    })
if ($workers.Count -eq 0) {
    Start-Process -FilePath $python -ArgumentList @('-B', '-u', '-m', 'platform_app.worker') -WorkingDirectory $root -WindowStyle Hidden
    Write-Output 'start worker'
} else {
    Write-Output "skip worker（已有 $($workers.Count) 个进程）"
}

# 看护放在 worker 之后：先有心跳，看护第一轮看到的就是 ALIVE，不会误判成"死了"
$supervisors = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*platform_app.supervisor*' })
if ($supervisors.Count -eq 0) {
    Start-Process -FilePath $python -ArgumentList @('-B', '-u', '-m', 'platform_app.supervisor') -WorkingDirectory $root -WindowStyle Hidden
    Write-Output 'start supervisor'
} else {
    Write-Output "skip supervisor（已有 $($supervisors.Count) 个进程）"
}

Write-Output ''
Write-Output '完成。体检：powershell -ExecutionPolicy Bypass -File scripts/dev/check_stack.ps1'
