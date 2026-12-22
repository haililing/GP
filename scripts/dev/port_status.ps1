# 打印本项目关心的端口状态（停止/启动脚本共用的最后一行体检）
# 用法：pwsh -NoProfile -File scripts/dev/port_status.ps1
foreach ($p in 5100, 18090, 18092, 18093, 18094, 18095, 18096) {
    $c = Get-NetTCPConnection -State Listen -LocalPort $p -ErrorAction SilentlyContinue
    if ($c) { '{0,-6} 仍在监听' -f $p } else { '{0,-6} 已停止' -f $p }
}
