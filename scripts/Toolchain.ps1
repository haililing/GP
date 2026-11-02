$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$cachedNode=Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe'
if (Test-Path -LiteralPath $cachedNode) { $script:projectNode=$cachedNode } else { $script:projectNode=(Get-Command node -ErrorAction Stop).Source }
$release=& $script:projectNode -p 'JSON.stringify({version:process.version,lts:process.release.lts || null})' | ConvertFrom-Json
if (!$release.lts) { throw '需要仍受支持的 Node LTS。当前项目验证版本为 Node 24.22.1 LTS；本脚本不会覆盖系统 Node。' }
$env:Path=(Split-Path -Parent $script:projectNode)+';'+$env:Path
$systemNpm=(Get-Command npm.cmd -ErrorAction Stop).Source
$script:projectNpmCli=Join-Path (Split-Path -Parent $systemNpm) 'node_modules\npm\bin\npm-cli.js'
if (!(Test-Path -LiteralPath $script:projectNpmCli)) { throw '找不到 npm-cli.js，请检查现有 Node 安装' }
function Invoke-ProjectNpm { & $script:projectNode $script:projectNpmCli @args }
