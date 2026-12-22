param(
    [string]$PlatformBase = 'http://127.0.0.1:5100/api/v1',
    [string]$PlatformCred = 'D:\GP-WebAutoTest\.local\credentials.json',
    [string]$RuoyiCred = 'D:\GP-WebAutoTest\.local\ruoyi-domain-runtime\credentials.json',
    [int]$Runs = 3,
    [string]$ProjectName = '高校实验室资产与维修平台（领域验收）',
    [switch]$SetupOnly
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$platform = Get-Content $PlatformCred -Raw | ConvertFrom-Json
$ruoyi = Get-Content $RuoyiCred -Raw | ConvertFrom-Json
$script:token = $null

function Api {
    param([string]$Method, [string]$Path, $Body, [hashtable]$Headers = @{})
    $h = @{ Authorization = "Bearer $($script:token)" }
    foreach ($k in $Headers.Keys) { $h[$k] = $Headers[$k] }
    $args = @{ Uri = "$PlatformBase$Path"; Method = $Method; Headers = $h; UseBasicParsing = $true }
    if ($null -ne $Body) {
        $args['Body'] = ($Body | ConvertTo-Json -Depth 10)
        $args['ContentType'] = 'application/json;charset=utf-8'
    }
    try {
        $resp = Invoke-WebRequest @args
        return ($resp.Content | ConvertFrom-Json)
    } catch {
        $detail = $_.ErrorDetails.Message
        $status = ''
        if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
        throw "API $Method $Path failed: HTTP $status $detail"
    }
}

$login = Api -Method Post -Path '/auth/login' -Body @{ username = 'admin'; password = $platform.admin.password }
$script:token = $login.data.access_token
Write-Host "login: ok user=$($login.data.user.username)"

function EnsureProject {
    $list = Api -Method Get -Path '/projects?page=1&page_size=100'
    $hit = $list.data.items | Where-Object { $_.name -eq $ProjectName } | Select-Object -First 1
    if ($hit) { Write-Host "project: reuse id=$($hit.id)"; return $hit.id }
    $created = Api -Method Post -Path '/projects' -Body @{ name = $ProjectName; description = '高校实验室设备资产与维修管理平台领域自动化验收项目'; enabled = $true }
    Write-Host "project: created id=$($created.data.id)"
    return $created.data.id
}

function EnsureEnvironment {
    param([int]$ProjectId)
    $body = @{ base_url = 'http://127.0.0.1'; allowed_origins = @('http://127.0.0.1'); description = '本机 RuoYi 前后端分离部署（Vite 80 + Spring Boot 8080）' }
    $null = Api -Method Put -Path "/projects/$ProjectId/environment" -Body $body
    Write-Host "environment: base_url=http://127.0.0.1"
}

function EnsureSecret {
    param([int]$ProjectId, [string]$Name, [string]$Value)
    $list = Api -Method Get -Path "/projects/$ProjectId/secrets?page=1&page_size=100"
    $hit = $list.data.items | Where-Object { $_.name -eq $Name -and $_.enabled } | Select-Object -First 1
    if ($hit) { Write-Host "secret: reuse $Name"; return }
    $null = Api -Method Post -Path "/projects/$ProjectId/secrets" -Body @{ name = $Name; value = $Value; enabled = $true }
    Write-Host "secret: created $Name (value not logged)"
}

function EnsurePage {
    param([int]$ProjectId, [string]$Name, [string]$Path, [string]$Purpose)
    $list = Api -Method Get -Path "/projects/$ProjectId/pages?page=1&page_size=100"
    $hit = $list.data.items | Where-Object { $_.name -eq $Name } | Select-Object -First 1
    if ($hit) { Write-Host "page: reuse $Name id=$($hit.id)"; return $hit.id }
    $created = Api -Method Post -Path "/projects/$ProjectId/pages" -Body @{ name = $Name; purpose = $Purpose; path = $Path; enabled = $true }
    Write-Host "page: created $Name id=$($created.data.id)"
    return $created.data.id
}

function EnsureElement {
    param([int]$PageId, [string]$Name, [string]$Purpose, [string]$Control, [string]$LocatorType, [string]$Locator,
          [string[]]$Actions, [bool]$Sensitive = $false, [bool]$Required = $false)
    $list = Api -Method Get -Path "/pages/$PageId/elements?page=1&page_size=100"
    $hit = $list.data.items | Where-Object { $_.name -eq $Name } | Select-Object -First 1
    $body = @{
        name = $Name; purpose = $Purpose; control_type = $Control; locator_type = $LocatorType
        locator_value = $Locator; allowed_actions = $Actions; input_constraints = @{}
        sensitive = $Sensitive; required = $Required; enabled = $true
    }
    if ($hit) {
        $missing = @($Actions | Where-Object { $hit.allowed_actions -notcontains $_ })
        $needPatch = $missing.Count -gt 0 -or $hit.locator_value -ne $Locator -or [bool]$hit.sensitive -ne $Sensitive
        if ($needPatch) {
            $null = Api -Method Patch -Path "/elements/$($hit.id)" -Body $body
            Write-Host "  element: patched $Name"
        } else {
            Write-Host "  element: reuse $Name id=$($hit.id)"
        }
        return $hit.id
    }
    $created = Api -Method Post -Path "/pages/$PageId/elements" -Body $body
    Write-Host "  element: created $Name id=$($created.data.id)"
    return $created.data.id
}

function EnsureState {
    param([int]$PageId, [string]$Code, [string]$Name, [string]$Purpose, $Rule)
    $list = Api -Method Get -Path "/pages/$PageId/states?page=1&page_size=100"
    $hit = $list.data.items | Where-Object { $_.code -eq $Code } | Select-Object -First 1
    if ($hit) { Write-Host "state: reuse $Code id=$($hit.id)"; return $hit.id }
    $created = Api -Method Post -Path "/pages/$PageId/states" -Body @{ code = $Code; name = $Name; purpose = $Purpose; rule = $Rule; enabled = $true }
    Write-Host "state: created $Code id=$($created.data.id)"
    return $created.data.id
}

function EnsureCase {
    param([int]$ProjectId, [string]$Name, [string]$Description)
    $list = Api -Method Get -Path "/test-cases?project_id=$ProjectId&page=1&page_size=100"
    $hit = $list.data.items | Where-Object { $_.name -eq $Name } | Select-Object -First 1
    if ($hit) { Write-Host "case: reuse $Name id=$($hit.id)"; return $hit.id }
    $created = Api -Method Post -Path '/test-cases' -Body @{ project_id = $ProjectId; name = $Name; description = $Description; enabled = $true }
    Write-Host "case: created $Name id=$($created.data.id)"
    return $created.data.id
}

$projectId = EnsureProject
EnsureEnvironment -ProjectId $projectId
EnsureSecret -ProjectId $projectId -Name 'ruoyi.username' -Value $ruoyi.asset_mgr.userName
EnsureSecret -ProjectId $projectId -Name 'ruoyi.password' -Value $ruoyi.asset_mgr.password

$loginPage = EnsurePage -ProjectId $projectId -Name 'RuoYi 登录页' -Path '/login' -Purpose 'RuoYi 领域系统登录页，输入账号密码并提交'
$indexPage = EnsurePage -ProjectId $projectId -Name 'RuoYi 工作台' -Path '/index' -Purpose '登录后的领域工作台，含六项设备统计与侧边菜单'
$devicePage = EnsurePage -ProjectId $projectId -Name 'RuoYi 设备台账' -Path '/asset/device' -Purpose '设备台账查询页，支持资产编号检索与状态查看'

$elUser = EnsureElement -PageId $loginPage -Name '登录-用户名输入框' -Purpose '输入平台账号' -Control 'input' -LocatorType 'css' -Locator '.login-form input[placeholder="账号"]' -Actions @('INPUT','ASSERT') -Required $true
$elPwd = EnsureElement -PageId $loginPage -Name '登录-密码输入框' -Purpose '输入账号密码，敏感字段' -Control 'input' -LocatorType 'css' -Locator '.login-form input[placeholder="密码"]' -Actions @('INPUT') -Sensitive $true -Required $true
$elSubmit = EnsureElement -PageId $loginPage -Name '登录-登录按钮' -Purpose '提交登录表单' -Control 'button' -LocatorType 'css' -Locator '.login-form button.el-button--primary' -Actions @('CLICK','ASSERT') -Required $true
$elWrapper = EnsureElement -PageId $indexPage -Name '工作台-登录后工作区' -Purpose '登录成功后出现的整体布局容器' -Control 'text' -LocatorType 'css' -Locator '.app-wrapper' -Actions @('WAIT','ASSERT')
$elSubMenu = EnsureElement -PageId $indexPage -Name '工作台-资产管理目录' -Purpose '侧边栏一级目录，展开后出现设备台账' -Control 'text' -LocatorType 'xpath' -Locator '//div[contains(@class,"el-sub-menu__title")][.//span[text()="资产管理"]]' -Actions @('CLICK','WAIT')
$elMenu = EnsureElement -PageId $indexPage -Name '工作台-设备台账菜单' -Purpose '侧边栏进入设备台账' -Control 'link' -LocatorType 'css' -Locator 'a[href="/asset/device"]' -Actions @('CLICK','ASSERT','WAIT')
$elSearchInput = EnsureElement -PageId $devicePage -Name '台账-资产编号查询框' -Purpose '按资产编号过滤台账' -Control 'input' -LocatorType 'css' -Locator 'input[placeholder="请输入资产编号"]' -Actions @('INPUT','ASSERT','WAIT')
$elSearchBtn = EnsureElement -PageId $devicePage -Name '台账-搜索按钮' -Purpose '提交查询条件' -Control 'button' -LocatorType 'text' -Locator '搜索' -Actions @('CLICK')
$elTable = EnsureElement -PageId $devicePage -Name '台账-设备表格' -Purpose '查询结果表格，用于断言唯一记录' -Control 'text' -LocatorType 'css' -Locator '.el-table' -Actions @('ASSERT','WAIT')

$null = EnsureState -PageId $indexPage -Code 'INDEX_READY' -Name '工作台已登录' -Purpose 'URL 进入 /index 表示登录成功并到达领域工作台' -Rule @{ match = 'all'; conditions = @(@{ type = 'url_contains'; value = '/index' }) }
$stateDevice = EnsureState -PageId $devicePage -Code 'DEVICE_PAGE_READY' -Name '设备台账已打开' -Purpose 'URL 进入 /asset/device 表示已从菜单进入台账页' -Rule @{ match = 'all'; conditions = @(@{ type = 'url_contains'; value = '/asset/device' }) }

$caseId = EnsureCase -ProjectId $projectId -Name 'RuoYi 领域登录与设备台账查询' -Description '专用账号登录（密码走 secret_ref），经工作台展开资产管理目录进入设备台账，按资产编号查询并断言唯一记录'

$steps = @(
    @{ step_no = 1; keyword_code = 'OPEN'; element_id = $null; params = @{ path = '/login' }; enabled = $true },
    @{ step_no = 2; keyword_code = 'INPUT'; element_id = $elUser; params = @{ value = $ruoyi.asset_mgr.userName }; enabled = $true },
    @{ step_no = 3; keyword_code = 'INPUT'; element_id = $elPwd; params = @{ value = @{ secret_ref = 'ruoyi.password' } }; enabled = $true },
    @{ step_no = 4; keyword_code = 'CLICK'; element_id = $elSubmit; params = @{}; enabled = $true },
    @{ step_no = 5; keyword_code = 'WAIT'; element_id = $elWrapper; params = @{ kind = 'visible' }; timeout_ms = 30000; enabled = $true },
    @{ step_no = 6; keyword_code = 'CLICK'; element_id = $elSubMenu; params = @{}; enabled = $true },
    @{ step_no = 7; keyword_code = 'WAIT'; element_id = $elMenu; params = @{ kind = 'visible' }; timeout_ms = 20000; enabled = $true },
    @{ step_no = 8; keyword_code = 'CLICK'; element_id = $elMenu; params = @{}; enabled = $true },
    @{ step_no = 9; keyword_code = 'WAIT'; element_id = $elSearchInput; params = @{ kind = 'visible' }; timeout_ms = 20000; expected_state_id = $stateDevice; enabled = $true },
    @{ step_no = 10; keyword_code = 'INPUT'; element_id = $elSearchInput; params = @{ value = 'SEED_DEV_01' }; enabled = $true },
    @{ step_no = 11; keyword_code = 'CLICK'; element_id = $elSearchBtn; params = @{}; enabled = $true },
    @{ step_no = 12; keyword_code = 'ASSERT'; element_id = $elTable; params = @{ kind = 'text_contains'; expected = 'SEED_DEV_01' }; timeout_ms = 20000; enabled = $true }
)
$null = Api -Method Put -Path "/test-cases/$caseId/steps" -Body @{ steps = $steps }
Write-Host "steps: saved $($steps.Count) for case $caseId"

if ($SetupOnly) {
    Write-Host "SETUP project=$projectId case=$caseId"
    return
}

$runResults = @()
for ($i = 1; $i -le $Runs; $i++) {
    $key = [guid]::NewGuid().ToString()
    $task = Api -Method Post -Path '/tasks' -Body @{ project_id = $projectId; case_ids = @($caseId) } -Headers @{ 'Idempotency-Key' = $key }
    $taskId = $task.data.id
    $submit = Api -Method Post -Path "/tasks/$taskId/submit" -Body @{}
    Write-Host "run ${i}: task=$taskId submit=$($submit.data.status)"
    $deadline = (Get-Date).AddSeconds(300)
    $status = $submit.data.status
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        $detail = Api -Method Get -Path "/tasks/$taskId"
        $status = $detail.data.status
        if ($status -in @('COMPLETED','FAILED','INTERRUPTED','CANCELLED')) { break }
    }
    $results = Api -Method Get -Path "/tasks/$taskId/results"
    $d = $results.data
    $case = @($d.cases)[0]
    $pass = @($case.steps | Where-Object { $_.status -eq 'PASS' }).Count
    $shots = @($case.steps | Where-Object { $_.screenshot_status -eq 'CAPTURED' }).Count
    $runResults += [pscustomobject]@{
        run = $i; task_id = $taskId; status = $status; run_id = $detail.data.run_id
        case_status = $case.status; steps_total = @($case.steps).Count
        steps_pass = $pass
        steps_fail = @($case.steps | Where-Object { $_.status -eq 'FAIL' }).Count
        screenshots = $shots
    }
    Write-Host ("run {0}: task={1} status={2} run_id={3} case={4} pass={5}/{6}" -f $i, $taskId, $status, $detail.data.run_id, $case.status, $pass, @($case.steps).Count)
}

$out = [pscustomobject]@{ generated_at = (Get-Date).ToString('o'); project_id = $projectId; case_id = $caseId; runs = $runResults }
$out | ConvertTo-Json -Depth 6 | Set-Content 'D:\GP-WebAutoTest\.local\ruoyi-domain-runtime\integration-runs.json' -Encoding UTF8
Write-Host ("SUMMARY runs={0} pass={1} fail={2}" -f $runResults.Count, @($runResults | Where-Object { $_.case_status -eq 'PASS' }).Count, @($runResults | Where-Object { $_.case_status -ne 'PASS' }).Count)
