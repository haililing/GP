$ErrorActionPreference='Stop'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'Toolchain.ps1')
Push-Location $projectRoot
try {
    & uv venv --python 3.12 .venv --allow-existing
    if ($LASTEXITCODE -ne 0) { throw 'Python 环境创建失败' }
    & uv pip sync --python .venv/Scripts/python.exe requirements.lock
    if ($LASTEXITCODE -ne 0) { throw '后端依赖安装失败' }
    & .venv\Scripts\python.exe -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { throw 'Chromium 安装失败' }
    if (!(Test-Path -LiteralPath '.local\config.json')) {
        & .venv\Scripts\python.exe -m scripts.bootstrap
        if ($LASTEXITCODE -ne 0) { throw '独立平台库初始化失败，请检查本机已授权 datasource 配置' }
        & icacls .local /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F" 'SYSTEM:(OI)(CI)F' | Out-Null
    }
    Set-Location (Join-Path $projectRoot 'frontend')
    Invoke-ProjectNpm ci
    if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败' }
    Invoke-ProjectNpm run build
    if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }
} finally { Pop-Location }
