$ErrorActionPreference='Stop'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'Toolchain.ps1')
Set-Location (Join-Path $projectRoot 'frontend')
Invoke-ProjectNpm run dev
exit $LASTEXITCODE
