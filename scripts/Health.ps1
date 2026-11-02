$ErrorActionPreference='Stop'
try {
    $result=Invoke-RestMethod -Uri 'http://127.0.0.1:5100/api/v1/health' -TimeoutSec 5
    $result.data | Format-List
    if (!$result.data.api -or !$result.data.database -or !$result.data.worker) { exit 1 }
} catch { Write-Error '本机 API 无法连接。'; exit 1 }
