# 后端构建：mvn 不在 PATH，用 ~/.m2/wrapper 里的 3.9.11；JDK 必须是 21（默认 JAVA_HOME 指向 JDK8，会编译失败）
#
# 从 .local/aredesign/tools/ 移到 scripts/a/：仓库根与日志目录改为按脚本位置推导，
# 不再写死 D:\GP-WebAutoTest，换目录/换机器也能跑。
#
# 用法：
#   pwsh -NoProfile -File scripts\a\build_be.ps1                 # 打包（跳过测试）
#   pwsh -NoProfile -File scripts\a\build_be.ps1 -Help           # 只打印将要执行的命令
#   pwsh -NoProfile -File scripts\a\build_be.ps1 -Offline:$false # 需要联网拉依赖时
# 打包前先停 18092（jar 被占用时 repackage 会失败）。
param(
    [switch]$SkipTests = $true,
    [string]$Goals = "package",
    [string]$Modules = "ruoyi-admin",
    [switch]$Offline,
    [string]$Repo = "D:\RuoYi-Vue",
    [switch]$Help
)

$ErrorActionPreference = 'Stop'
$platformRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$logDir = Join-Path $platformRoot '.local\aredesign\logs'

$mvn = (Get-ChildItem "$env:USERPROFILE\.m2\wrapper\dists\apache-maven-3.9.11" -Recurse -Filter "mvn.cmd" -ErrorAction SilentlyContinue |
        Select-Object -First 1).FullName
if (-not $mvn) { throw "找不到 maven（~/.m2/wrapper）" }

$javaHome = 'C:\Program Files\Java\jdk-21.0.12.1'
if (-not (Test-Path -LiteralPath $javaHome)) { throw "找不到 JDK21：$javaHome" }

$mvnArgs = @()
if ($Offline) { $mvnArgs += '-o' }
if ($SkipTests) { $mvnArgs += '-DskipTests' }
if ($Modules) { $mvnArgs += @('-pl', $Modules, '-am') }
$mvnArgs += $Goals

if ($Help) {
    Write-Output "maven     : $mvn"
    Write-Output "JAVA_HOME : $javaHome"
    Write-Output "repo      : $Repo"
    Write-Output "log       : $(Join-Path $logDir 'mvn-last.log')"
    Write-Output "cmd       : mvn $($mvnArgs -join ' ')"
    exit 0
}

New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$env:JAVA_HOME = $javaHome

Push-Location $Repo
try {
    & $mvn @mvnArgs 2>&1 | Tee-Object -FilePath (Join-Path $logDir 'mvn-last.log')
    $code = $LASTEXITCODE
    Write-Output "MVN_EXIT=$code"
    exit $code
} finally {
    Pop-Location
}
