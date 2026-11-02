$ErrorActionPreference='Stop'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'Toolchain.ps1')
Push-Location $projectRoot
try {
    & .venv\Scripts\python.exe -m scripts.export_contract
    if ($LASTEXITCODE -ne 0) { throw 'OpenAPI 校验失败' }
    & .venv\Scripts\python.exe -m ruff check platform_app scripts tests
    if ($LASTEXITCODE -ne 0) { throw 'Python 静态检查失败' }
    & .venv\Scripts\python.exe -m pytest -q --tb=short --junitxml=.local/pytest-final.xml --cov=platform_app --cov-report=term --cov-report=json:.local/coverage.json
    if ($LASTEXITCODE -ne 0) { throw '后端/Worker 验证失败，停止后续集成' }
    Set-Location (Join-Path $projectRoot 'frontend')
    foreach ($task in @('lint','test','build')) {
        Invoke-ProjectNpm run $task
        if ($LASTEXITCODE -ne 0) { throw "前端 $task 失败" }
    }
    Invoke-ProjectNpm audit
    if ($LASTEXITCODE -ne 0) { throw '依赖审计有未处理问题' }
    Set-Location $projectRoot
    & .venv\Scripts\python.exe -m scripts.check_secrets
    if ($LASTEXITCODE -ne 0) { throw '待交付文件存在秘密或可恢复令牌，停止交付' }
} finally { Pop-Location }
