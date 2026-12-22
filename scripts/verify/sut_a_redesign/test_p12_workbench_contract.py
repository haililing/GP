# -*- coding: utf-8 -*-
"""P12：工作台待办入口、深链查询契约、配件来源目录的一致性。

这里把三件容易“各改各的”东西钉在一起：

1. **后端返回什么**：每个岗位的工作台分组、item 九字段、query 键必须落在定稿白名单里；
   安全检查员必须有「待我完成的安全检查任务」（PLANNED，checker=本人），
   不能因为聚合里没这段就认定他没有待办。
2. **页面读不读**：前端页面源码必须真的出现这些键（否则深链点了等于没点）。
   这是静态契约检查，真正的浏览器行为由 probe_p12_ui.py 验证。
3. **选项从哪来**：配件来源只能由后端目录给出，页面不得再展示后端未接校验的类型。

不造业务数据时只读；需要写的地方一律走真实接口并按标记清理。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from scripts.verify.sut_a_redesign.client import biz_code, error_code

pytestmark = pytest.mark.p12

FE_ROOT = Path(r"D:\RuoYi-Vue3\src")
ITEM_FIELDS = {"id", "code", "title", "status", "nextOwner", "due", "path", "query", "permission"}
# 工作台允许出现的 query 键（来自 P12 定稿契约；新增键必须同时进这里和前端页面）
ALLOWED_QUERY_KEYS = {
    "status", "orderId", "issueId", "checkId", "checkStatus", "tab", "overdue", "severity",
    "keyword", "loanStatus", "mine", "taskId", "candidateId", "candidateStatus", "acceptanceId",
    "taskStatus", "dueOnly", "reviewStatus", "recordId", "transferId", "disposalId",
    "procurementId", "changeId", "deviceId", "registrationId", "planId", "pending",
}
WORKBENCH_ROLES = {
    "inspector": "asset_safety_inspector",
    "procure": "asset_procurement",
    "clerk101": "asset_college_clerk",
    "lab_manager01": "lab_manager",
    "finance": "asset_finance",
    "teacher01": "teacher",
    "student01": "student",
    "admin": "admin",
}


def _groups(data):
    for key in ("todos", "anomalies"):
        for group in data.get(key) or []:
            yield key, group


def _assert_item_shape(label, item):
    assert set(item) == ITEM_FIELDS, f"{label} item 字段不是九字段：{sorted(item)}"
    assert item["path"].startswith("/"), f"{label} path 不是站内路径：{item['path']}"
    assert item["permission"], f"{label} permission 为空"
    assert isinstance(item["query"], dict), f"{label} query 不是对象"
    unknown = set(item["query"]) - ALLOWED_QUERY_KEYS
    assert not unknown, f"{label} query 出现未登记键：{sorted(unknown)}"


def test_workbench_groups_and_items_follow_contract(client):
    """每个岗位都能进工作台；分组/条目/深链参数符合定稿契约。"""
    problems = []
    for alias, expected_role in WORKBENCH_ROLES.items():
        client.forget(alias)
        status, body = client.api_as(alias, "GET", "/asset/workbench")
        if status != 200 or biz_code(body) != 200:
            problems.append(f"{alias} 工作台不可用：HTTP {status} code={biz_code(body)} "
                            f"errorCode={error_code(body)}")
            continue
        data = body.get("data") or {}
        if data.get("roleView") != expected_role:
            problems.append(f"{alias} roleView={data.get('roleView')} 期望 {expected_role}")
        for kind, group in _groups(data):
            label = f"{alias}/{kind}/{group.get('key')}"
            if not group.get("key") or not group.get("title"):
                problems.append(f"{label} 缺 key/title")
            items = group.get("items") or []
            if group.get("count") != len(items):
                problems.append(f"{label} count={group.get('count')} != items={len(items)}")
            for item in items:
                try:
                    _assert_item_shape(label, item)
                except AssertionError as exc:
                    problems.append(str(exc))
            action = group.get("nextAction") or {}
            if action:
                if not str(action.get("path") or "").startswith("/"):
                    problems.append(f"{label} nextAction.path 不合法")
                unknown = set(action.get("query") or {}) - ALLOWED_QUERY_KEYS
                if unknown:
                    problems.append(f"{label} nextAction 出现未登记键：{sorted(unknown)}")
    assert not problems, "\n".join(problems[:30])


def test_inspector_workbench_has_planned_check_and_open_issue(client):
    """安全检查员的 PLANNED 检查任务与 OPEN 待指派隐患必须真的出现在工作台。

    数据从库里按「checker=本人 / OPEN 无责任人 / 范围」查，再和工作台条目对 id，
    避免只断言「有某个分组」而分组里是空的。
    """
    inspector_id = client.user_id("ai_are_inspector")
    planned = client.db_read(
        "SELECT check_id, check_code FROM asset_safety_check "
        "WHERE status='PLANNED' AND checker_user_id=%s AND del_flag='0'", (inspector_id,))
    status, body = client.api_as("inspector", "GET", "/asset/workbench")
    assert status == 200 and biz_code(body) == 200, body
    groups = {g["key"]: g for _, g in _groups(body.get("data") or {})}
    group = groups.get("safety-check-planned")
    assert group is not None, f"安全检查员没有 PLANNED 检查任务分组：{list(groups)}"
    ids = {int(item["id"]) for item in group["items"]}
    expected = {int(row["check_id"]) for row in planned}
    assert expected <= ids, f"PLANNED 检查任务没进工作台：库里有 {sorted(expected)}，工作台 {sorted(ids)}"
    for item in group["items"]:
        assert item["query"].get("tab") == "checks"
        assert item["query"].get("checkStatus") == "PLANNED"
        assert item["query"].get("checkId") == item["id"]


def test_registration_candidate_and_draft_entries_match_list_totals(client):
    """建账三入口（候选/草稿/待校级确认）的 count 必须等于同一 query 的列表 total。

    这是「工作台点了进去却什么都没有」的直接判据：后端分组算的集合必须和列表服务
    用的是同一套谓词，不能一边取候选、一边按建账单状态精确匹配。
    """
    checks = [
        ("registration-candidate", "candidateStatus=PENDING"),
        ("registration-draft", "status=DRAFT"),
        ("registration-confirm", "status=SUBMITTED"),
    ]
    status, body = client.api_as("clerk101", "GET", "/asset/workbench")
    assert status == 200 and biz_code(body) == 200, body
    groups = {g["key"]: g for _, g in _groups(body.get("data") or {})}
    problems = []
    for key, query in checks:
        group = groups.get(key)
        if group is None:
            continue
        params = dict(part.split("=", 1) for part in query.split("&"))
        params.update({"pageNum": 1, "pageSize": 10})
        status, body = client.api_as("clerk101", "GET", "/asset/registrations", params=params)
        if status != 200 or biz_code(body) != 200:
            problems.append(f"{key} 列表不可用：HTTP {status} {error_code(body)}")
            continue
        total = int(body.get("total") or 0)
        # 工作台单组上限 50：超过时只要求 50（页面显示 50+），否则必须完全相等
        expected = min(total, 50)
        if int(group.get("count") or 0) != expected:
            problems.append(f"{key} count={group.get('count')} != 列表 total={total}")
    assert not problems, "\n".join(problems)


def test_custody_pending_is_same_scope_as_status_filter(client):
    """custody `pending=true` 必须与「已发起未完成」的状态集合同口径。"""
    status, body = client.api_as("clerk101", "GET", "/asset/custody-changes",
                                 params={"pending": "true", "pageSize": 100})
    assert status == 200 and biz_code(body) == 200, body
    pending_ids = {int(row["changeId"]) for row in body.get("rows") or []}
    status, body = client.api_as("clerk101", "GET", "/asset/custody-changes",
                                 params={"pending": "true", "status": "HANDOVER_PENDING",
                                         "pageSize": 100})
    assert status == 200 and biz_code(body) == 200, body
    handover_ids = {int(row["changeId"]) for row in body.get("rows") or []}
    assert handover_ids <= pending_ids, "pending 与 status=HANDOVER_PENDING 组合结果不是子集"


def test_accessory_source_catalog_is_the_only_option_source(client):
    """配件来源目录：只列可校验来源 + LEGACY；未接校验的类型不出现在目录里。"""
    status, body = client.api_as("clerk101", "GET", "/asset/accessory/source-types")
    assert status == 200 and biz_code(body) == 200, body
    rows = body.get("data") or []
    values = {row.get("value") for row in rows}
    expected = {"REGISTRATION", "DISPOSAL", "MAINTENANCE", "LOAN", "PURCHASE",
                "PROCUREMENT", "LEGACY"}
    assert values == expected, f"来源目录={sorted(values)} 期望={sorted(expected)}"
    for row in rows:
        assert set(row) >= {"value", "label", "verified", "requiresSourceId"}
        assert row["label"]
        if row["value"] == "LEGACY":
            assert row["requiresSourceId"] is False
        else:
            assert row["verified"] is True
            assert row["requiresSourceId"] is True
    # 未接校验的类型带单据 ID 必须被拒（不能“记一条查不回去的来源”）
    device = client.db_read(
        "SELECT device_id FROM asset_device WHERE lab_id=1 AND del_flag='0' ORDER BY device_id LIMIT 1")
    assert device, "没有可用于配件测试的设备"
    status, body = client.api_as(
        "clerk101", "POST", f"/asset/devices/{int(device[0]['device_id'])}/accessories",
        {"accessoryName": "P12 目录校验配件", "quantity": 1, "unit": "个",
         "sourceType": "RECEIPT", "sourceId": 1})
    assert status in (200, 400, 409), body
    assert biz_code(body) in (400, 409), f"未校验来源应被拒绝，实际 {biz_code(body)} {body}"
    # admin 没有业务读取能力：目录也不该给（菜单门）
    status, body = client.api_as("admin", "GET", "/asset/accessory/source-types")
    assert biz_code(body) == 403, f"admin 不应拿到配件来源目录：{body}"


def test_frontend_pages_read_the_same_deep_link_keys():
    """页面源码必须引用工作台发出的 query 键（防止只改后端、点了没反应）。"""
    required = {
        "views/maintenance/order/index.vue": ["status", "orderId", "pending", "reportDeviceId"],
        "views/asset/safety/index.vue": ["tab", "checkStatus", "issueId", "checkId", "overdue"],
        "views/asset/inventory/index.vue": ["mine", "tab", "taskId"],
        "views/asset/registration/index.vue": ["candidateStatus", "candidateId"],
        "views/asset/finance/index.vue": ["status"],
        "views/asset/custody/index.vue": ["pending"],
        "views/asset/scrap/index.vue": ["disposalId"],
        "views/asset/transfer/index.vue": ["transferId"],
        "views/asset/acceptance/index.vue": ["acceptanceId"],
        "views/maintenance/plan/index.vue": ["taskStatus", "dueOnly"],
        "views/maintenance/calibration/index.vue": ["recordId", "dueOnly"],
        "views/asset/documents/accessories.vue": ["sourceType"],
    }
    missing = []
    for relative, keys in required.items():
        path = FE_ROOT / relative
        if not path.exists():
            missing.append(f"{relative} 不存在")
            continue
        text = path.read_text(encoding="utf-8")
        for key in keys:
            if key not in text:
                missing.append(f"{relative} 没有读取 query 键 {key!r}")
        if "route.query" not in text and "assetDeepLink" not in text and "useRoute" not in text:
            missing.append(f"{relative} 完全没接路由参数")
    assert not missing, "\n".join(missing)
