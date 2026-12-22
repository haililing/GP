# 检查本地全套服务状态：MySQL/Redis、4 个后端、4 个前端、平台 API
# 用法：powershell -ExecutionPolicy Bypass -File scripts/dev/check_stack.ps1
$targets = @(
    @{ name = '环境 A 后端';     port = 18092; kind = 'backend' },
    @{ name = '环境 A 前端';     port = 18090; kind = 'frontend' },
    @{ name = '环境 B 后端';     port = 18094; kind = 'backend' },
    @{ name = '环境 B 前端';     port = 18093; kind = 'frontend' },
    @{ name = '变体 后端';       port = 18096; kind = 'backend' },
    @{ name = '变体 前端';       port = 18095; kind = 'frontend' },
    @{ name = '平台 API/UI';     port = 5100;  kind = 'api' }
)

$svc = Get-Service -Name 'MySQL80', 'Redis' -ErrorAction SilentlyContinue
foreach ($s in $svc) {
    $state = if ($s.Status -eq 'Running') { 'OK' } else { 'FAIL' }
    Write-Output ("{0,-6} {1} ({2})" -f $state, $s.DisplayName, $s.Status)
}

$failed = 0
foreach ($t in $targets) {
    $path = if ($t.kind -eq 'backend') { '/captchaImage' } else { '/' }
    $url = "http://127.0.0.1:$($t.port)$path"
    try {
        $r = Invoke-WebRequest -Uri $url -TimeoutSec 6 -UseBasicParsing
        $state = if ($r.StatusCode -eq 200) { 'OK' } else { "HTTP $($r.StatusCode)" }
    } catch {
        $state = 'FAIL'
        $failed++
    }
    Write-Output ("{0,-6} {1,-14} :{2}" -f $state, $t.name, $t.port)
}

# 中文编码体检：库里一旦出现 U+FFFD，页面上就是方块字
# （2026-11-30 事故：SUT-B 的 002_seed.sql 被当作 UTF-8 解码，347 个单元格损坏，而用例全绿没报错）
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$scanScript = Join-Path $root 'scripts\verify\scan_mojibake.py'
$venvPython = Join-Path $root '.venv\Scripts\python.exe'
$dbFailed = 0
if ((Test-Path $scanScript) -and (Test-Path $venvPython)) {
    $scanOut = @(& $venvPython -B $scanScript --quiet 2>&1)
    $scanCode = $LASTEXITCODE
    $lastLine = if ($scanOut.Count -gt 0) { $scanOut[-1] } else { '无输出' }
    if ($scanCode -eq 0) {
        Write-Output ("{0,-6} {1}" -f 'OK', "中文编码  $lastLine")
    } else {
        $dbFailed++
        Write-Output ("{0,-6} {1}" -f 'FAIL', "中文编码  $lastLine")
        foreach ($line in $scanOut) { Write-Output "       $line" }
    }
} else {
    Write-Output ("{0,-6} {1}" -f 'SKIP', '中文编码（缺 scan_mojibake.py 或 .venv）')
}

if ($failed -gt 0 -or $dbFailed -gt 0) {
    Write-Output ""
    if ($failed -gt 0) {
        Write-Output "有 $failed 个端口未就绪。先跑：powershell -ExecutionPolicy Bypass -File scripts/dev/start_stack.ps1"
    }
    if ($dbFailed -gt 0) {
        Write-Output "数据库中文编码检查未通过：上面 FAIL 行列出了库、表、列。"
    }
} else {
    Write-Output ""
    Write-Output "全部就绪：A http://127.0.0.1:18090  平台 http://127.0.0.1:5100"
}
