# A 系统演示环境一键重建（可重复执行）
#
# 依次：演示数据 → 基线快照 → 变体快照 → 三环境恢复 → 平台快照行回写 → 运行时健康检查。
# 已经按这个顺序真实跑过 P12 验收（seed 双跑一致、快照指纹 3efe44ed / aef927f4），
# 这个脚本只是把它固化成入口，避免下次靠回忆命令顺序。
#
# 用法：
#   pwsh -NoProfile -File scripts\a\init_demo_env.ps1                 # 复用 source_db 现有演示数据，只重建快照/恢复
#   pwsh -NoProfile -File scripts\a\init_demo_env.ps1 -WithSeed       # 先重新生成演示数据（两遍幂等由 seed 脚本自己保证）
#   pwsh -NoProfile -File scripts\a\init_demo_env.ps1 -WithSeed -SeedRuns 2
#
# 前置：MySQL/Redis 在跑；三个 SUT 可用 scripts/env/start_sut.py 起；本机 18092/18094/18096。
param(
    [switch]$WithSeed,
    [int]$SeedRuns = 2,
    [string]$Snapshot = "snapshot_v1",
    [string]$Variant = "variant_v1",
    [string]$SeedVersion = "demo-p12-v2"
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$py = Join-Path $root '.venv\Scripts\python.exe'
$uploads = Join-Path $root '.local\aredesign\demo-uploads'

function Run-Py([string]$label, [string[]]$argv) {
    Write-Output "== $label"
    & $py @argv
    if ($LASTEXITCODE -ne 0) { throw "$label 失败（exit $LASTEXITCODE）" }
}

if ($WithSeed) {
    if ($SeedRuns -lt 1) { throw '-SeedRuns 至少为 1' }
    for ($i = 1; $i -le $SeedRuns; $i++) {
        Run-Py "生成演示数据（第 $i/$SeedRuns 遍）" @(
            'scripts/seed/build_demo_dataset.py', '--confirm', '--uploads', $uploads)
    }
    Run-Py '演示数据校验（含幂等对比）' @(
        'scripts/verify/sut_a_redesign/demo_data_check.py')
}

Run-Py "重建基线快照 $Snapshot" @(
    'scripts/env/build_snapshot.py', '--code', $Snapshot, '--env', 'env_a',
    '--uploads', $uploads, '--seed-version', $SeedVersion, '--profile', 'a-common')
Run-Py "重建变体快照 $Variant" @(
    'scripts/env/build_variant.py', '--base', $Snapshot, '--db', 'ry_asset_variant', '--code', $Variant)

Run-Py '恢复 env_a' @('scripts/env/restore.py', '--env', 'env_a', '--snapshot', $Snapshot)
Run-Py '恢复 env_b' @('scripts/env/restore.py', '--env', 'env_b', '--snapshot', $Snapshot)
Run-Py '恢复 env_variant' @('scripts/env/restore.py', '--env', 'env_variant', '--snapshot', $Variant)

Run-Py "回写平台快照行 $Snapshot" @('scripts/env/update_snapshot_row.py', '--code', $Snapshot)
Run-Py "回写平台快照行 $Variant" @('scripts/env/update_snapshot_row.py', '--code', $Variant)

Write-Output ''
Write-Output '演示环境已重建。启动顺序：'
Write-Output '  pwsh -NoProfile -File scripts\Start.ps1                 # 测试平台 API + Worker + 看护'
Write-Output '  .venv\Scripts\python.exe scripts\env\start_sut.py --env env_a'
Write-Output '  .venv\Scripts\python.exe scripts\env\start_sut.py --env env_b --xmx 512m'
Write-Output '  .venv\Scripts\python.exe scripts\env\start_sut.py --env env_variant --xmx 512m'
Write-Output "账号与角色演示路径见 HANDOVER.md「演示环境」；口令只在 .local（不落文档/截图）。"