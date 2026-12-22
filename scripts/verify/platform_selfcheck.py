"""平台自证：从 HTTP API 造一个临时项目，把平台机制各跑一遍，逐条判定。

为什么不是"再写一批业务用例"：用例是可重写资产，写完就旧了。这里自证的是**平台**——
它能不能跑、跑失败时是不是只红一条、能力缺口是不是 SKIP、取消是不是真的停、试运行是不是不占资源、
证据是不是落盘、跨项目是不是 404。

数据全部带 `SELFCHECK_` 前缀，收尾把项目停用，一条谓词就能清干净。
用法：
    .venv\\Scripts\\python.exe -B scripts\\verify\\platform_selfcheck.py
    ... --keep     # 保留项目便于人工看结果
    ... --base http://127.0.0.1:5100 --sut http://127.0.0.1:18090
"""

import argparse
import atexit
import json
import pathlib
import secrets
import sys
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parents[2]

# 崩在中途也要把项目停用：自证数据可以留，但不能留在"可用"状态里
_CLEANUP = {"pid": None, "token": None, "pending": False, "base": "http://127.0.0.1:5100"}


def _disable_project():
    if not (_CLEANUP["pending"] and _CLEANUP["pid"] and _CLEANUP["token"]):
        return
    try:
        requests.patch(
            f"{_CLEANUP['base']}/api/v1/projects/{_CLEANUP['pid']}",
            json={"name": f"SELFCHECK_{_CLEANUP['pid']}", "enabled": False},
            headers=_CLEANUP["token"],
            timeout=10,
        )
        print(f"（自动收尾）项目 #{_CLEANUP['pid']} 已停用")
    except Exception:  # noqa: BLE001 - 收尾失败不该掩盖真正的失败原因
        print(f"（自动收尾）项目 #{_CLEANUP['pid']} 停用失败，需人工处理")


atexit.register(_disable_project)


class Checker:
    def __init__(self, base):
        self.base = base.rstrip("/") + "/api/v1"
        self.results = []

    def token(self, role="admin"):
        cfg = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))
        res = requests.post(self.base + "/auth/login", json=cfg[role], timeout=10)
        res.raise_for_status()
        return {"Authorization": "Bearer " + res.json()["data"]["access_token"]}, res.json()["data"]["user"]

    def call(self, method, path, token, json_body=None, expect=200, headers=None):
        res = requests.request(
            method,
            self.base + path,
            json=json_body if json_body is not None else ({} if method != "GET" else None),
            headers={**token, **(headers or {})},
            timeout=60,
        )
        if expect is not None and res.status_code != expect:
            raise AssertionError(f"{method} {path} -> {res.status_code} {res.text[:300]}")
        return res

    def record(self, name, ok, detail=""):
        self.results.append((name, ok, detail))
        line = f"  [{'PASS' if ok else 'FAIL'}] {name}  {detail}"
        try:
            print(line)
        except UnicodeEncodeError:
            # 控制台是 GBK（PowerShell 管道重定向常见）时，⑪ 这类圈码字符会炸，
            # 而一条打印失败不该让整份自证没有结论。
            print(line.encode("gbk", "replace").decode("gbk"))


def wait_task(chk, token, task_id, timeout=180):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = chk.call("GET", f"/tasks/{task_id}", token).json()["data"]
        if data["status"] in {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}:
            return data
        time.sleep(2)
    raise AssertionError(f"任务 {task_id} 超时未结束")


def build_project(chk, token, sut, name=None):
    stamp = time.strftime("%m%d%H%M%S") + secrets.token_hex(2)
    project = chk.call(
        "POST", "/projects", token, {"name": name or f"SELFCHECK_{stamp}"}, 201
    ).json()["data"]
    pid = project["id"]
    chk.call(
        "PUT",
        f"/projects/{pid}/environment",
        token,
        {"base_url": sut, "allowed_origins": [sut], "description": "自证用"},
    )
    page = chk.call(
        "POST", f"/projects/{pid}/pages", token, {"name": "登录页", "path": "/login"}, 201
    ).json()["data"]
    present = chk.call(
        "POST",
        f"/pages/{page['id']}/elements",
        token,
        {
            "name": "账号输入框",
            "control_type": "input",
            "locator_type": "css",
            "locator_value": 'input[type="password"]',
            "allowed_actions": ["WAIT", "INPUT", "ASSERT", "CLICK"],
        },
        201,
    ).json()["data"]
    absent = chk.call(
        "POST",
        f"/pages/{page['id']}/elements",
        token,
        {
            "name": "不存在的元素",
            "control_type": "text",
            "locator_type": "css",
            "locator_value": "#sc-definitely-missing",
            "allowed_actions": ["WAIT", "ASSERT"],
        },
        201,
    ).json()["data"]
    return pid, page, present, absent


# `--keep` 用的固定项目名：界面上要能一眼找到、能当着人跑一遍，所以不能叫 SELFCHECK_<时间戳>。
# 保留 SELFCHECK 字样是为了"它仍然是自证数据"这件事不被忘掉。
KEEP_PROJECT_NAME = "自证基线 SELFCHECK"


def archive_previous_baseline(chk, token):
    """把上一次的同名基线改名归档并停用。

    界面上永远只有一个"活着"的自证基线；历史不删除也不改名成无意义的串，而是加 `-归档-<id>`
    后缀 —— 这样"上一轮自证是什么样"还能翻回去看，而列表里不会堆一排同名项目。
    """
    archived = 0
    for item in chk.call("GET", "/projects?page_size=100", token).json()["data"]["items"]:
        if item["name"] == KEEP_PROJECT_NAME and item.get("enabled"):
            chk.call(
                "PATCH",
                f"/projects/{item['id']}",
                token,
                {"name": f"{KEEP_PROJECT_NAME}-归档-{item['id']}", "enabled": False},
            )
            archived += 1
    return archived


def make_case(chk, token, pid, name, steps, requires=None, status=201):
    case = chk.call(
        "POST",
        "/test-cases",
        token,
        {"project_id": pid, "name": name, **({"requires": requires} if requires else {})},
        status,
    ).json()["data"]
    chk.call("PUT", f"/test-cases/{case['id']}/steps", token, {"steps": steps})
    return case


def run_cases(chk, token, pid, case_ids, timeout=240):
    task = chk.call(
        "POST",
        "/tasks",
        token,
        {"project_id": pid, "case_ids": case_ids},
        201,
        headers={"Idempotency-Key": secrets.token_hex(16)},
    ).json()["data"]
    chk.call("POST", f"/tasks/{task['id']}/submit", token, {}, 202)
    done = wait_task(chk, token, task["id"], timeout)
    report = chk.call("GET", f"/tasks/{task['id']}/results", token).json()["data"]
    return done, report, task["id"]


# SUT 前端的接口前缀：`.env.development` 的 VITE_APP_BASE_API，vite 代理会把这个前缀去掉再转给后端。
# 不加前缀直接打 /login 会被前端路由吃掉，返回 404 —— 这是"脚本自己打错了地址"，不是 SUT 的问题。
SUT_API = "/dev-api"

# ⑪ 的靶子：凡是"从设备库里挑设备"的下拉，都必须能搜到默认候选之外的设备。
# 每项 = (用例名, 路径, page_key, 页面名, 页面 marker, 打开弹窗的按钮, 设备下拉)
REMOTE_TARGETS = (
    (
        "SC_远程下拉_报修",
        "/maintenance/order",
        "sc.maint",
        "维修工单",
        "maintenance-page",
        "maintenance-create",
        "maintenance-create-device",
    ),
    (
        "SC_远程下拉_校准",
        "/maintenance/calibration",
        "sc.calib",
        "校准计划",
        "calibration-page",
        "calibration-create",
        "calibration-form-device",
    ),
    (
        "SC_远程下拉_保养",
        "/maintenance/plan",
        "sc.planpage",
        "保养计划",
        "plan-page",
        "plan-create",
        "plan-form-device",
    ),
)


def sut_token_for(sut):
    """用 `.local` 里的 SUT 管理员账号换一个 RuoYi token（`sys.account.captchaEnabled=false`）。"""
    cred = json.loads(
        (ROOT / ".local/ruoyi-domain-runtime/credentials.json").read_text(encoding="utf-8")
    )["admin"]
    res = requests.post(
        sut.rstrip("/") + SUT_API + "/login",
        json={"username": cred["userName"], "password": cred["password"]},
        timeout=15,
    )
    res.raise_for_status()
    body = res.json()
    if body.get("code") != 200:
        raise AssertionError(f"SUT 登录失败：{body.get('msg')}")
    return body["token"]


def pick_remote_device(sut, token):
    """挑一台"不在默认候选页里"的在用设备。

    报修设备下拉默认只加载一页候选（20 台，按 device_id 倒序）。第二页的第一台必然不在第一页里，
    所以它能被选中，只能是因为远程搜索真的把请求发到了后端 —— 这就是这条自证的鉴别力。
    """
    url = sut.rstrip("/") + SUT_API + "/asset/device/list"
    head = {"Authorization": "Bearer " + token}
    query = {"pageSize": 20, "deviceStatus": "IN_USE"}
    first = requests.get(url, params={**query, "pageNum": 1}, headers=head, timeout=15).json().get("rows") or []
    second = requests.get(url, params={**query, "pageNum": 2}, headers=head, timeout=15).json().get("rows") or []
    if not first or not second:
        raise AssertionError("SUT 在用设备不足两页，构造不出远程搜索场景")
    known = {row["deviceId"] for row in first}
    return next(row for row in second if row["deviceId"] not in known and row.get("assetCode"))


def advanced_checks(chk, token, pid, page, sut_url):
    """⑧ 登录（Profile + 凭据 + 角色绑定）、⑨ 执行矩阵、⑩ 上传、⑪ 远程下拉。

    这四条与前七个不同：它们要真的打一次被测系统，所以依赖 SUT 在跑、
    依赖 `.local` 里的账号存在。任一条失败不影响其余几条的判定。
    """
    # ---- 页面与登录四件套（element_key 由 Profile.login_strategy 引用）
    chk.call(
        "PATCH",
        f"/pages/{page['id']}",
        token,
        {"name": "登录页", "path": "/login", "page_key": "sc.login", "enabled": True},
    )

    def element(key, name, control_type, locator_value, actions, page_id=None, locator_type="css"):
        res = chk.call(
            "POST",
            f"/pages/{page_id or page['id']}/elements",
            token,
            {
                "name": name,
                "element_key": key,
                "control_type": control_type,
                "locator_type": locator_type,
                "locator_value": locator_value,
                "allowed_actions": actions,
            },
            201,
        ).json()["data"]
        return res["id"]

    # 登录四件套：Profile.login_strategy 按 element_key 引用它们
    element("sc.account", "账号", "input", '.login-form input[placeholder="账号"]', ["INPUT", "WAIT", "ASSERT"])
    element("sc.password", "密码", "input", 'input[type="password"]', ["INPUT", "WAIT", "ASSERT"])
    element("sc.submit", "登录按钮", "button", ".login-form button.el-button--primary", ["CLICK", "WAIT", "ASSERT"])
    success = element("sc.success", "登录成功区域", "text", ".app-wrapper", ["WAIT", "ASSERT"])

    chk.call(
        "PUT",
        f"/projects/{pid}/profile",
        token,
        {
            "variant_code": "SELFCHECK",
            "org_depth": 2,
            "login_strategy": {
                "page": "sc.login",
                "username": "sc.account",
                "password": "sc.password",
                "submit": "sc.submit",
                "success": "sc.success",
            },
            "locator_strategy": [],
            "capabilities": ["module.selfcheck"],
            "variables": {},
        },
    )

    sut = json.loads(
        (ROOT / ".local/ruoyi-domain-runtime/credentials.json").read_text(encoding="utf-8")
    )["admin"]
    for suffix, value in (("username", sut["userName"]), ("password", sut["password"])):
        chk.call(
            "POST",
            f"/projects/{pid}/secrets",
            token,
            {"name": f"sut_admin.{suffix}", "value": value},
            201,
        )
    chk.call(
        "POST",
        f"/projects/{pid}/roles",
        token,
        {"role_key": "sut_admin", "secret_name": "sut_admin"},
        201,
    )

    login_case = make_case(
        chk,
        token,
        pid,
        "SC_登录",
        [
            {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": "sut_admin"}},
            {
                "step_no": 2,
                "keyword_code": "WAIT",
                "element_id": success,
                "params": {"kind": "visible"},
                "timeout_ms": 15000,
            },
        ],
    )
    try:
        done, report, _ = run_cases(chk, token, pid, [login_case["id"]])
        status = {item["case_name"]: item["status"] for item in report["cases"]}
        chk.record(
            "⑧ 登录：Profile + 凭据 + 角色绑定串起来能用",
            status.get("SC_登录") == "PASS",
            f"task={done['status']} case={status.get('SC_登录')}",
        )
    except Exception as error:  # noqa: BLE001 - 自证脚本要报告失败，不是崩掉
        chk.record("⑧ 登录：Profile + 凭据 + 角色绑定串起来能用", False, str(error)[:200])

    # ---- ⑨ 执行矩阵：提交时按视口展开，每条 TaskCase 自带视口
    try:
        matrix = chk.call(
            "POST",
            "/tasks",
            token,
            {
                "project_id": pid,
                "case_ids": [login_case["id"]],
                "viewports": ["1280x800", "1440x900"],
            },
            201,
            headers={"Idempotency-Key": secrets.token_hex(16)},
        ).json()["data"]
        # 快照在提交时才冻结，所以要 submit 之后再看
        chk.call("POST", f"/tasks/{matrix['id']}/submit", token, {}, 202)
        frozen = chk.call("GET", f"/tasks/{matrix['id']}", token).json()["data"]
        cases = (frozen.get("snapshot") or {}).get("cases") or []
        viewports = sorted({item.get("viewport") for item in cases if item.get("viewport")})
        chk.record(
            "⑨ 执行矩阵：两个视口在提交时展开成两条冻结用例",
            len(cases) == 2 and viewports == ["1280x800", "1440x900"],
            f"cases={len(cases)} viewports={viewports}",
        )
        chk.call("POST", f"/tasks/{matrix['id']}/cancel", token, {"reason": "自证：矩阵任务不执行"})
    except Exception as error:  # noqa: BLE001
        chk.record("⑨ 执行矩阵：两个视口在提交时展开成两条冻结用例", False, str(error)[:200])

    # ---- ⑩ 上传：文件按相对路径取、落盘后能被 SUT 接受
    try:
        upload_root = ROOT / "storage" / "uploads"
        upload_root.mkdir(parents=True, exist_ok=True)
        fixture = upload_root / "selfcheck.png"
        if not fixture.exists():
            # 1x1 PNG：内容不重要，"能不能送进去"才重要
            fixture.write_bytes(
                bytes.fromhex(
                    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                    "890000000a49444154789c6300010000050001"
                    "0d0a2db40000000049454e44ae426082"
                )
            )
        safety = chk.call(
            "POST",
            f"/projects/{pid}/pages",
            token,
            {"name": "实验室安全", "path": "/asset/safety", "page_key": "sc.safety"},
            201,
        ).json()["data"]
        safety_marker = element(
            "sc.safety.page", "安全页", "text", '[data-testid="safety-page"]', ["WAIT", "ASSERT"],
            page_id=safety["id"],
        )
        # 上传框在"隐患照片"对话框里：先点第一行的照片按钮，el-upload 的 input 才会挂进 DOM
        photo_button = element(
            "sc.safety.photo", "隐患照片按钮", "button",
            "(//*[@data-testid='safety-issue-photo'])[1]", ["CLICK", "WAIT"],
            page_id=safety["id"], locator_type="xpath",
        )
        issues_tab = element(
            "sc.safety.tab", "隐患标签", "button", "#tab-issues", ["CLICK", "WAIT"],
            page_id=safety["id"],
        )
        file_input = element(
            "sc.upload",
            "现场照片文件输入",
            "input",
            "(//input[@type='file'])[1]",
            ["UPLOAD"],
            page_id=safety["id"],
            locator_type="xpath",
        )
        upload_case = make_case(
            chk,
            token,
            pid,
            "SC_上传",
            [
                {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": "sut_admin"}},
                {"step_no": 2, "keyword_code": "OPEN", "params": {"path": "/asset/safety"}},
                {
                    "step_no": 3,
                    "keyword_code": "WAIT",
                    "element_id": safety_marker,
                    "params": {"kind": "visible"},
                    "timeout_ms": 15000,
                },
                {"step_no": 4, "keyword_code": "CLICK", "element_id": issues_tab, "params": {}},
                {"step_no": 5, "keyword_code": "CLICK", "element_id": photo_button, "params": {}},
                {
                    "step_no": 6,
                    "keyword_code": "UPLOAD",
                    "element_id": file_input,
                    "params": {"files": ["selfcheck.png"]},
                },
            ],
        )
        done, report, _ = run_cases(chk, token, pid, [upload_case["id"]])
        status = {item["case_name"]: item["status"] for item in report["cases"]}
        chk.record(
            "⑩ 上传：相对路径取文件并送进页面",
            status.get("SC_上传") == "PASS",
            f"case={status.get('SC_上传')}",
        )
    except Exception as error:  # noqa: BLE001
        chk.record("⑩ 上传：相对路径取文件并送进页面", False, str(error)[:200])

    # ---- ⑪ 远程下拉：三处"选设备"的下拉都必须能按资产编号搜到默认候选之外的设备
    # 为什么单列：借用页、报修页、校准页、保养计划页都曾写死 pageSize 一次拉全量，
    # A 有 556 台在用设备，屏幕外那些按资产编号搜直接"无匹配数据"，而设备好好地躺在库里。
    # 样本取"第二页第一台"：本地过滤永远选不中，只有 remote-method 真的发出请求才可能 PASS。
    try:
        sut_token = sut_token_for(sut_url)
        target = pick_remote_device(sut_url, sut_token)
        label = f"{target['assetCode']} / {target['deviceName']}"
        remote_cases = []
        for case_name, path, page_key, page_title, marker, opener, selector in REMOTE_TARGETS:
            pg = chk.call(
                "POST",
                f"/projects/{pid}/pages",
                token,
                {"name": page_title, "path": path, "page_key": page_key},
                201,
            ).json()["data"]
            marker_id = element(
                f"{page_key}.page",
                f"{page_title}页",
                "text",
                f'[data-testid="{marker}"]',
                ["WAIT", "ASSERT"],
                page_id=pg["id"],
            )
            opener_id = element(
                f"{page_key}.open",
                f"{page_title}新增按钮",
                "button",
                f'[data-testid="{opener}"]',
                ["CLICK", "WAIT"],
                page_id=pg["id"],
            )
            select_id = element(
                f"{page_key}.device",
                f"{page_title}设备下拉",
                "element_select",
                f'[data-testid="{selector}"]',
                ["SELECT", "WAIT"],
                page_id=pg["id"],
            )
            remote_cases.append(
                make_case(
                    chk,
                    token,
                    pid,
                    case_name,
                    [
                        {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": "sut_admin"}},
                        {"step_no": 2, "keyword_code": "OPEN", "params": {"path": path}},
                        {
                            "step_no": 3,
                            "keyword_code": "WAIT",
                            "element_id": marker_id,
                            "params": {"kind": "visible"},
                            "timeout_ms": 15000,
                        },
                        {"step_no": 4, "keyword_code": "CLICK", "element_id": opener_id, "params": {}},
                        {
                            "step_no": 5,
                            "keyword_code": "WAIT",
                            "element_id": select_id,
                            "params": {"kind": "visible"},
                            "timeout_ms": 10000,
                        },
                        {
                            "step_no": 6,
                            "keyword_code": "SELECT",
                            "element_id": select_id,
                            "params": {"by": "label", "query": target["assetCode"], "option": label},
                            "timeout_ms": 20000,
                        },
                    ],
                )
            )
        done, report, _ = run_cases(chk, token, pid, [case["id"] for case in remote_cases])
        status = {item["case_name"]: item["status"] for item in report["cases"]}
        expected = [name for name, *_rest in REMOTE_TARGETS]
        red = {name: status.get(name) for name in expected if status.get(name) != "PASS"}
        chk.record(
            "⑪ 远程下拉：报修/校准/保养三处都能搜到默认候选之外的设备",
            not red,
            f"asset={target['assetCode']} task={done['status']} 未过={red or '无'}",
        )
    except Exception as error:  # noqa: BLE001
        chk.record(
            "⑪ 远程下拉：报修/校准/保养三处都能搜到默认候选之外的设备", False, str(error)[:200]
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description="平台自证")
    parser.add_argument("--base", default="http://127.0.0.1:5100")
    parser.add_argument("--sut", default="http://127.0.0.1:18090")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument(
        "--no-advanced", action="store_true", help="跳过登录/矩阵/上传/远程下拉四条（需要 SUT 在跑）"
    )
    args = parser.parse_args(argv)

    chk = Checker(args.base)
    token, _ = chk.token("admin")
    tester_token, _ = chk.token("tester")
    print(f"平台 {args.base} / 被测前端 {args.sut}")

    if args.keep:
        archived = archive_previous_baseline(chk, token)
        print(f"上一次的自证基线已归档（改名 + 停用）：{archived} 个")

    pid, page, present, absent = (
        build_project(chk, token, args.sut, KEEP_PROJECT_NAME)
        if args.keep
        else build_project(chk, token, args.sut)
    )
    _CLEANUP.update(pid=pid, token=token, pending=not args.keep, base=args.base)
    print(f"临时项目 #{pid}")

    ok_steps = [
        {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/login"}},
        {
            "step_no": 2,
            "keyword_code": "WAIT",
            "element_id": present["id"],
            "params": {"kind": "visible"},
            "timeout_ms": 8000,
        },
    ]
    fail_steps = [
        {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/login"}},
        {
            "step_no": 2,
            "keyword_code": "WAIT",
            "element_id": absent["id"],
            "params": {"kind": "visible"},
            "timeout_ms": 900,
        },
    ]
    case_ok = make_case(chk, token, pid, "SC_打开登录页", ok_steps)
    case_fail = make_case(chk, token, pid, "SC_等待不存在的元素", fail_steps)
    case_skip = make_case(chk, token, pid, "SC_能力缺口", ok_steps, requires=["module.selfcheck_absent"])

    # ---- ① 跑三条：一条 PASS、一条 FAIL、一条 SKIP
    task = chk.call(
        "POST",
        "/tasks",
        token,
        {"project_id": pid, "case_ids": [case_ok["id"], case_fail["id"], case_skip["id"]]},
        201,
        headers={"Idempotency-Key": secrets.token_hex(16)},
    ).json()["data"]
    chk.call("POST", f"/tasks/{task['id']}/submit", token, {}, 202)
    done = wait_task(chk, token, task["id"])
    report = chk.call("GET", f"/tasks/{task['id']}/results", token).json()["data"]
    status = {item["case_name"]: item["status"] for item in report["cases"]}
    chk.record("① 功能结论：断言行得通的用例 PASS", status.get("SC_打开登录页") == "PASS", str(status))
    chk.record(
        "② 失败隔离：等不到元素只红这一条，不拖垮整批",
        status.get("SC_等待不存在的元素") == "FAIL" and done["status"] == "COMPLETED",
        f"task={done['status']} case={status.get('SC_等待不存在的元素')}",
    )
    skip_case = next((item for item in report["cases"] if item["case_name"] == "SC_能力缺口"), {})
    chk.record(
        "③ 能力缺口 SKIP：任务仍算完成",
        skip_case.get("status") == "SKIPPED"
        and "CAPABILITY_MISSING" in str(skip_case.get("skip_reason") or "")
        and done["status"] == "COMPLETED",
        f"skip_reason={skip_case.get('skip_reason')}",
    )

    # ---- ② 证据：证据包是 zip，单张截图能从 /artifacts 取回
    pack = requests.get(f"{chk.base}/tasks/{task['id']}/evidence", headers=token, timeout=30)
    artifact_id = next(
        (
            step.get("evidence", {}).get("artifact_id") or step.get("artifact_id")
            for case in report["cases"]
            for step in case["steps"]
            if (step.get("evidence") or {}).get("artifact_id") or step.get("artifact_id")
        ),
        None,
    )
    shot = requests.get(f"{chk.base}/artifacts/{artifact_id}", headers=token, timeout=30) if artifact_id else None
    chk.record(
        "④ 证据：证据包可下载、截图可取回",
        pack.status_code == 200
        and "zip" in (pack.headers.get("content-type") or "")
        and len(pack.content) > 500
        and shot is not None
        and shot.status_code == 200,
        f"zip={len(pack.content)}B artifact={artifact_id}",
    )

    # ---- ③ 取消
    pending = chk.call(
        "POST",
        "/tasks",
        token,
        {"project_id": pid, "case_ids": [case_ok["id"]]},
        201,
        headers={"Idempotency-Key": secrets.token_hex(16)},
    ).json()["data"]
    cancelled = chk.call(
        "POST", f"/tasks/{pending['id']}/cancel", token, {"reason": "自证：取消未提交的任务"}
    ).json()["data"]
    chk.record("⑤ 取消：等待中的任务立刻 CANCELLED", cancelled["status"] == "CANCELLED", cancelled["status"])

    # ---- ④ 单步试运行：秒级返回、不进任务列表
    before = chk.call("GET", "/tasks?page_size=1", token).json()["data"]["total"]
    probe = chk.call(
        "POST", f"/test-cases/{case_ok['id']}/probe", token, {"step_no": 2}
    ).json()["data"]
    after = chk.call("GET", "/tasks?page_size=1", token).json()["data"]["total"]
    chk.record(
        "⑥ 试运行：返回步骤结论与截图，且不产生任务记录",
        before == after and probe.get("failure") is None and bool(probe.get("screenshot")),
        f"tasks {before}->{after} failure={probe.get('failure')} shot={bool(probe.get('screenshot'))}",
    )

    # ---- ⑤ 跨项目 404（权限结构）
    hidden = requests.get(
        f"{chk.base}/projects/{pid}", headers=tester_token, timeout=10
    )
    chk.record("⑦ 跨项目：非成员访问一律 404", hidden.status_code == 404, str(hidden.status_code))

    if not args.no_advanced:
        advanced_checks(chk, token, pid, page, args.sut)

    # ---- 收尾
    if not args.keep:
        chk.call("PATCH", f"/projects/{pid}", token, {"name": f"SELFCHECK_{pid}", "enabled": False})
        _CLEANUP["pending"] = False
        print(f"项目 #{pid} 已停用（名字仍以 SELFCHECK_ 开头，一条谓词可清）")
    else:
        print(f"项目 #{pid}「{KEEP_PROJECT_NAME}」保留并启用，可直接在界面上展示")

    failed = [name for name, ok, _ in chk.results if not ok]
    print(f"\n自证 {len(chk.results) - len(failed)}/{len(chk.results)} 通过")
    if failed:
        print("未通过：" + "；".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
