param(
    [string]$BaseUrl = 'http://127.0.0.1:8080',
    [string]$CredentialsPath = 'D:\GP-WebAutoTest\.local\ruoyi-domain-runtime\credentials.json',
    [string]$RunId = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$cred = Get-Content $CredentialsPath -Raw | ConvertFrom-Json
if (-not $RunId) { $RunId = (Get-Date -Format 'HHmmss') }
$script:results = @()

function Api {
    param([string]$Method, [string]$Path, $Body, [string]$Token)
    $headers = @{}
    if ($Token) { $headers['Authorization'] = "Bearer $Token" }
    $args = @{ Uri = "$BaseUrl$Path"; Method = $Method; Headers = $headers; UseBasicParsing = $true }
    if ($Body -ne $null) {
        $args['Body'] = ($Body | ConvertTo-Json -Depth 8)
        $args['ContentType'] = 'application/json;charset=utf-8'
    }
    try {
        $resp = Invoke-WebRequest @args
        $json = $null
        try { $json = $resp.Content | ConvertFrom-Json } catch { }
        return [pscustomobject]@{ http = [int]$resp.StatusCode; body = $json; raw = $resp.Content }
    } catch {
        $r = $_.Exception.Response
        if ($r) {
            $reader = New-Object System.IO.StreamReader($r.GetResponseStream())
            $text = $reader.ReadToEnd()
            $json = $null
            try { $json = $text | ConvertFrom-Json } catch { }
            return [pscustomobject]@{ http = [int]$r.StatusCode; body = $json; raw = $text }
        }
        return [pscustomobject]@{ http = 0; body = $null; raw = $_.Exception.Message }
    }
}

function Check {
    param([string]$Name, [bool]$Ok, [string]$Detail)
    $script:results += [pscustomobject]@{ case = $Name; pass = $Ok; detail = $Detail }
    $flag = if ($Ok) { 'PASS' } else { 'FAIL' }
    Write-Output ("[{0}] {1} :: {2}" -f $flag, $Name, $Detail)
}

function Login {
    param([string]$User, [string]$Password)
    $r = Api -Method 'Post' -Path '/login' -Body @{ username = $User; password = $Password }
    if ($r.http -ne 200 -or -not $r.body.token) { throw "login failed for $User : $($r.raw)" }
    return $r.body.token
}

$mgrToken = Login 'asset_mgr' $cred.asset_mgr.password
$labToken = Login 'lab_user01' $cred.lab_user01.password
Check 'login.asset_manager' ([bool]$mgrToken) 'token acquired'
Check 'login.lab_user' ([bool]$labToken) 'token acquired'

# ---------- 只读与统计 ----------
$dash = Api 'Get' '/asset/dashboard/summary' $null $mgrToken
Check 'dashboard.summary' ($dash.body.code -eq 200 -and $null -ne $dash.body.data.deviceTotal) ("deviceTotal=" + $dash.body.data.deviceTotal)

$loanList = Api 'Get' '/asset/loan/list' $null $mgrToken
Check 'loan.list' ($loanList.body.code -eq 200) ("total=" + $loanList.body.total)

$orderList = Api 'Get' '/asset/maintenance/list' $null $mgrToken
Check 'maintenance.list' ($orderList.body.code -eq 200) ("total=" + $orderList.body.total)

$devList = Api 'Get' '/asset/device/list?pageSize=50' $null $mgrToken
Check 'device.list.join' ($devList.body.code -eq 200 -and $devList.body.rows[0].labName) ("first=" + $devList.body.rows[0].assetCode)

# ---------- 设备新增与基础校验 ----------
$code = "AI_AUTO_TEST_$RunId"
$newDevice = @{
    assetCode = $code; deviceName = "AI_AUTO_TEST_${RunId}_设备"; categoryId = 1; labId = 1; departmentId = 103
    model = 'PROBE-1'; serialNo = "SN_$RunId"; location = 'A101-99'; purchaseDate = '2026-01-10'
    purchasePrice = 1200.50; manufacturer = '自动化探针'; warrantyUntil = '2028-01-10'
}
$created = Api 'Post' '/asset/device' $newDevice $mgrToken
Check 'device.create' ($created.body.code -eq 200) ("code=" + $created.body.code + " msg=" + $created.body.msg)

$dupBody = $newDevice.Clone(); $dupBody.deviceName = $newDevice.deviceName + '_重复'
$dup = Api 'Post' '/asset/device' $dupBody $mgrToken
Check 'device.duplicate_code' ($dup.body.data.errorCode -eq 'ASSET_CODE_DUPLICATE') ("errorCode=" + $dup.body.data.errorCode + " msg=" + $dup.body.msg)

$badPrice = $newDevice.Clone(); $badPrice.assetCode = "AI_AUTO_TEST_${RunId}_P"; $badPrice.serialNo = "SN_${RunId}_P"; $badPrice.purchasePrice = -5
$neg = Api 'Post' '/asset/device' $badPrice $mgrToken
Check 'device.negative_price' ($neg.body.data.errorCode -eq 'DEVICE_PRICE_INVALID') ("errorCode=" + $neg.body.data.errorCode)

$badLab = $newDevice.Clone(); $badLab.assetCode = "AI_AUTO_TEST_${RunId}_L"; $badLab.serialNo = "SN_${RunId}_L"; $badLab.labId = 999999
$labErr = Api 'Post' '/asset/device' $badLab $mgrToken
Check 'device.lab_not_enabled' ($labErr.body.data.errorCode -eq 'LAB_NOT_ENABLED') ("errorCode=" + $labErr.body.data.errorCode)

$found = Api 'Get' ("/asset/device/list?assetCode=" + $code) $null $mgrToken
$deviceId = $null
if ($found.body.code -eq 200 -and $found.body.total -ge 1) { $deviceId = $found.body.rows[0].deviceId }
Check 'device.created_lookup' ($found.body.total -eq 1 -and $deviceId) ("deviceId=" + $deviceId + " status=" + $(if ($deviceId) { $found.body.rows[0].deviceStatus } else { '-' }))

if (-not $deviceId) {
    $summary = [pscustomobject]@{ runId = $RunId; deviceCode = $code; total = $script:results.Count;
        passed = @($script:results | Where-Object { $_.pass }).Count; failed = @($script:results | Where-Object { -not $_.pass }).Count
        aborted = 'device creation failed; dependent cases skipped'; cases = $script:results }
    $summary | ConvertTo-Json -Depth 6 | Set-Content "D:\GP-WebAutoTest\.local\ruoyi-domain-runtime\api-probe-$RunId.json" -Encoding UTF8
    Write-Output ("SUMMARY(total={0},passed={1},failed={2}) ABORTED before dependent cases" -f $summary.total, $summary.passed, $summary.failed)
    exit 1
}

$searchById = Api 'Get' ("/asset/device/" + $deviceId) $null $mgrToken
Check 'device.detail' ($searchById.body.code -eq 200 -and $searchById.body.data.assetCode -eq $code) ("assetCode=" + $searchById.body.data.assetCode)

# ---------- 设备状态机 ----------
$toUse = Api 'Put' ("/asset/device/" + $deviceId + "/status") @{ targetStatus = 'IN_USE'; reason = '领用启用' } $mgrToken
$afterUse = Api 'Get' ("/asset/device/" + $deviceId) $null $mgrToken
Check 'device.status.IN_STOCK_to_IN_USE' ($toUse.body.code -eq 200 -and $afterUse.body.data.deviceStatus -eq 'IN_USE') ("status=" + $afterUse.body.data.deviceStatus)

$illegal = Api 'Put' ("/asset/device/" + $deviceId + "/status") @{ targetStatus = 'ON_LOAN'; reason = '非法直达借出' } $mgrToken
Check 'device.status.illegal_transition' ($illegal.body.data.errorCode -eq 'DEVICE_STATUS_CONFLICT') ("errorCode=" + $illegal.body.data.errorCode)

$noReason = Api 'Put' ("/asset/device/" + $deviceId + "/status") @{ targetStatus = 'SCRAPPED'; reason = '' } $mgrToken
Check 'device.status.reason_required' (($noReason.body.code -in @(400,500)) -and ($noReason.body.msg -match '不能为空')) ("code=" + $noReason.body.code + " msg=" + $noReason.body.msg)

# ---------- 借用链 ----------
$loanBody = @{ deviceId = $deviceId; purpose = "AI_AUTO_TEST_${RunId}_借用用途"; borrowTime = '2026-11-13 09:00:00'; expectedReturnTime = '2026-11-20 18:00:00' }
$loanAdd = Api 'Post' '/asset/loan' $loanBody $mgrToken
$loans = Api 'Get' ("/asset/loan/list?deviceId=" + $deviceId) $null $mgrToken
$loanId = $null
if ($loans.body.code -eq 200 -and @($loans.body.rows).Count -ge 1) { $loanId = $loans.body.rows[0].loanId }
Check 'loan.create' ($loanAdd.body.code -eq 200 -and $loanId) ("loanId=" + $loanId + " msg=" + $loanAdd.body.msg)
if (-not $loanId) { throw 'loan creation failed, cannot continue loan chain' }

$dupLoanBody = $loanBody.Clone(); $dupLoanBody.purpose = $loanBody.purpose + '_重复'
$dupLoan = Api 'Post' '/asset/loan' $dupLoanBody $mgrToken
Check 'loan.duplicate_active' ($dupLoan.body.data.errorCode -eq 'LOAN_ACTIVE_DUPLICATE' -or $dupLoan.body.data.errorCode -eq 'DEVICE_STATUS_CONFLICT') ("errorCode=" + $dupLoan.body.data.errorCode + " msg=" + $dupLoan.body.msg)

$approve = Api 'Post' ("/asset/loan/" + $loanId + "/approve") @{ approveRemark = '同意借用' } $mgrToken
Check 'loan.approve' ($approve.body.code -eq 200) ("code=" + $approve.body.code)

$borrow = Api 'Post' ("/asset/loan/" + $loanId + "/borrow") $null $mgrToken
$devAfterBorrow = Api 'Get' ("/asset/device/" + $deviceId) $null $mgrToken
Check 'loan.borrow' ($borrow.body.code -eq 200 -and $devAfterBorrow.body.data.deviceStatus -eq 'ON_LOAN') ("deviceStatus=" + $devAfterBorrow.body.data.deviceStatus)

$scrapOnLoan = Api 'Put' ("/asset/device/" + $deviceId + "/status") @{ targetStatus = 'SCRAPPED'; reason = '借出期间尝试报废' } $mgrToken
Check 'device.scrap_blocked_by_loan' ($scrapOnLoan.body.data.errorCode -in @('DEVICE_HAS_ACTIVE_LOAN', 'DEVICE_STATUS_CONFLICT')) ("errorCode=" + $scrapOnLoan.body.data.errorCode)

$return = Api 'Post' ("/asset/loan/" + $loanId + "/return") @{ returnRemark = '自动化归还' } $mgrToken
$devAfterReturn = Api 'Get' ("/asset/device/" + $deviceId) $null $mgrToken
Check 'loan.return' ($return.body.code -eq 200 -and $devAfterReturn.body.data.deviceStatus -eq 'IN_USE') ("deviceStatus=" + $devAfterReturn.body.data.deviceStatus)

$doubleReturn = Api 'Post' ("/asset/loan/" + $loanId + "/return") @{} $mgrToken
Check 'loan.double_return_blocked' ($doubleReturn.body.data.errorCode -eq 'LOAN_STATUS_CONFLICT') ("errorCode=" + $doubleReturn.body.data.errorCode)

# ---------- 维修链 ----------
$orderBody = @{ deviceId = $deviceId; faultLevel = 'HIGH'; faultDescription = "AI_AUTO_TEST_${RunId}_屏幕无显示" }
$orderAdd = Api 'Post' '/asset/maintenance' $orderBody $mgrToken
$orders = Api 'Get' ("/asset/maintenance/list?deviceId=" + $deviceId) $null $mgrToken
$orderId = $null
if ($orders.body.code -eq 200 -and @($orders.body.rows).Count -ge 1) { $orderId = $orders.body.rows[0].orderId }
Check 'maintenance.create' ($orderAdd.body.code -eq 200 -and $orderId) ("orderId=" + $orderId + " msg=" + $orderAdd.body.msg)
if (-not $orderId) { throw 'maintenance creation failed, cannot continue maintenance chain' }

$startOrder = Api 'Post' ("/asset/maintenance/" + $orderId + "/start") @{ remark = '开始检修' } $mgrToken
$devInMaint = Api 'Get' ("/asset/device/" + $deviceId) $null $mgrToken
Check 'maintenance.start' ($startOrder.body.code -eq 200 -and $devInMaint.body.data.deviceStatus -eq 'IN_MAINTENANCE') ("deviceStatus=" + $devInMaint.body.data.deviceStatus)

$loanOnMaint = Api 'Post' '/asset/loan' @{ deviceId = $deviceId; purpose = '维修中借用'; borrowTime = '2026-11-14 09:00:00'; expectedReturnTime = '2026-11-15 18:00:00' } $mgrToken
Check 'loan.blocked_in_maintenance' ($loanOnMaint.body.data.errorCode -eq 'DEVICE_IN_MAINTENANCE') ("errorCode=" + $loanOnMaint.body.data.errorCode)

$accept = Api 'Post' ("/asset/maintenance/" + $orderId + "/submit-acceptance") @{ handlingResult = '已更换电源模块' } $mgrToken
Check 'maintenance.submit_acceptance' ($accept.body.code -eq 200) ("code=" + $accept.body.code)

$back = Api 'Post' ("/asset/maintenance/" + $orderId + "/return-to-process") @{ acceptanceRemark = '验收不通过，重新处理' } $mgrToken
$afterBack = Api 'Get' ("/asset/maintenance/" + $orderId) $null $mgrToken
Check 'maintenance.return_to_process' ($back.body.code -eq 200 -and $afterBack.body.data.maintenanceStatus -eq 'PROCESSING') ("status=" + $afterBack.body.data.maintenanceStatus)

$accept2 = Api 'Post' ("/asset/maintenance/" + $orderId + "/submit-acceptance") @{ handlingResult = '二次处理完成' } $mgrToken
$complete = Api 'Post' ("/asset/maintenance/" + $orderId + "/complete") @{ handlingResult = '二次处理完成'; acceptanceRemark = '验收通过'; maintenanceCost = 260.00 } $mgrToken
$devAfterComplete = Api 'Get' ("/asset/device/" + $deviceId) $null $mgrToken
Check 'maintenance.complete' ($complete.body.code -eq 200 -and $devAfterComplete.body.data.deviceStatus -eq 'IN_USE') ("deviceStatus=" + $devAfterComplete.body.data.deviceStatus)

$records = Api 'Get' ("/asset/maintenance/" + $orderId + "/records") $null $mgrToken
Check 'maintenance.records' ($records.body.code -eq 200 -and $records.body.data.Count -ge 6) ("records=" + $records.body.data.Count + " types=" + (($records.body.data | ForEach-Object { $_.recordType }) -join ','))

$reopen = Api 'Post' ("/asset/maintenance/" + $orderId + "/start") @{} $mgrToken
Check 'maintenance.terminal_blocked' ($reopen.body.data.errorCode -eq 'MAINTENANCE_STATUS_CONFLICT') ("errorCode=" + $reopen.body.data.errorCode)

# ---------- 导出 ----------
$export = Api 'Get' '/asset/device/export' $null $mgrToken
$firstLine = ($export.raw -split "`r?`n")[0]
Check 'device.export' ($export.http -eq 200 -and $firstLine -match '资产编号') ("header=" + $firstLine)

# ---------- 使用人员权限 ----------
$labRouters = Api 'Get' '/getRouters' $null $labToken
$labTitles = @()
foreach ($m in $labRouters.body.data) { foreach ($c in $m.children) { $labTitles += $c.meta.title } }
Check 'lab.menus' ($labTitles -contains '设备台账' -and ($labTitles -notcontains '实验室管理') -eq $false) ("titles=" + ($labTitles -join ','))

$labCreate = Api 'Post' '/asset/device' @{ assetCode = "AI_AUTO_TEST_${RunId}_NO"; deviceName = 'x'; categoryId = 1; labId = 1; departmentId = 103 } $labToken
Check 'lab.device_create_denied' ($labCreate.http -eq 403 -or $labCreate.body.code -eq 403 -or $labCreate.body.code -eq 500) ("http=" + $labCreate.http + " code=" + $labCreate.body.code)

$labList = Api 'Get' '/asset/device/list?pageSize=50' $null $labToken
$labScrapped = @($labList.body.rows | Where-Object { $_.deviceStatus -eq 'SCRAPPED' }).Count
Check 'lab.device_list_no_scrapped' ($labList.body.code -eq 200 -and $labScrapped -eq 0) ("total=" + $labList.body.total)

$labStatus = Api 'Put' ("/asset/device/" + $deviceId + "/status") @{ targetStatus = 'SCRAPPED'; reason = '越权尝试' } $labToken
Check 'lab.device_status_denied' ($labStatus.http -eq 403 -or $labStatus.body.code -eq 403 -or $labStatus.body.code -eq 500) ("http=" + $labStatus.http + " code=" + $labStatus.body.code)

$labDash = Api 'Get' '/asset/dashboard/summary' $null $labToken
Check 'lab.dashboard' ($labDash.body.code -eq 200) ("deviceTotal=" + $labDash.body.data.deviceTotal + " pendingLoan=" + $labDash.body.data.pendingLoanCount)

$labApprove = Api 'Post' ("/asset/loan/" + $loanId + "/approve") @{ approveRemark = '越权审批' } $labToken
Check 'lab.loan_approve_denied' ($labApprove.http -eq 403 -or $labApprove.body.code -eq 403 -or $labApprove.body.code -eq 500) ("http=" + $labApprove.http + " code=" + $labApprove.body.code)

$summary = [pscustomobject]@{
    runId = $RunId
    deviceCode = $code
    deviceId = $deviceId
    loanId = $loanId
    orderId = $orderId
    total = $script:results.Count
    passed = @($script:results | Where-Object { $_.pass }).Count
    failed = @($script:results | Where-Object { -not $_.pass }).Count
    cases = $script:results
}
$summary | ConvertTo-Json -Depth 6 | Set-Content "D:\GP-WebAutoTest\.local\ruoyi-domain-runtime\api-probe-$RunId.json" -Encoding UTF8
Write-Output ("SUMMARY total={0} passed={1} failed={2} deviceId={3} loanId={4} orderId={5}" -f $summary.total, $summary.passed, $summary.failed, $deviceId, $loanId, $orderId)

