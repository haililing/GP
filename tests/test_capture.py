"""元素采集：扫描候选的形状、导入幂等、状态探测的边界。

扫描本身（开浏览器、登录、导航）靠 `scripts/dev/probe_capture.py` 现场验证——
在 pytest 里跑真浏览器会让 30 秒的用例变成 3 分钟且结果取决于 Vite 有没有热。
这里守的是**不依赖浏览器的那些判断**：控件类型推断、testid 分组、定位器唯一性收敛、
导入幂等、状态探测的标识符白名单。
"""

from platform_app import element_capture


class FakeLocator:
    def __init__(self, count, visible=True):
        self._count, self._visible = count, visible

    def count(self):
        return self._count

    def is_visible(self):
        return self._visible


class FakeAdapter:
    """按选择器查表返回 count —— 模拟"这页上有几个匹配"。"""

    def __init__(self, table):
        self.table = table

    def locate(self, element):
        key = f'{element["locator_type"]}={element["locator_value"]}'
        count, visible = self.table.get(key, (0, False))
        return FakeLocator(count, visible)


# ---------------------------------------------------------------------------
# 控件类型推断
# ---------------------------------------------------------------------------

def test_control_type_covers_the_four_ep_shapes():
    # el-input 把 attrs 透传到内部 input：标签就是 input
    assert element_capture.control_type({"tag": "input", "type": "text"}) == "input"
    # el-select 落在外层容器：必须识别成 element_select，否则 SELECT 动作落不到 combobox
    assert element_capture.control_type({"tag": "div", "classes": ["el-select"]}) == "element_select"
    # el-date-editor 是 div 包 input：类型按 input 算
    assert element_capture.control_type({"tag": "div", "classes": ["el-date-editor"]}) == "input"
    assert element_capture.control_type({"tag": "button"}) == "button"
    assert element_capture.control_type({"tag": "textarea"}) == "textarea"


def test_container_with_inner_input_is_not_an_input():
    """整页容器里有 input，不代表容器是输入框。

    第一次扫 /asset/device 时 `device-page`（div.app-container）被识别成 input，
    因为规则只看"里面有 input"。下钻只对长得像表单字段的容器成立。
    """
    page = {"tag": "div", "classes": ["app-container"], "inner_field": {"tag": "input"}}
    assert element_capture.control_type(page) == "text"
    field = {"tag": "div", "classes": ["el-input"], "inner_field": {"tag": "input"}}
    assert element_capture.control_type(field) == "input"


def test_file_input_gets_upload_instead_of_input(tmp_path):
    item = {"tag": "input", "type": "file"}
    actions = element_capture.allowed_actions(item, "input")
    assert actions == ["UPLOAD", "WAIT", "ASSERT"]


# ---------------------------------------------------------------------------
# 候选收敛
# ---------------------------------------------------------------------------

def _candidate(adapter, **overrides):
    item = {
        "testid": "device-create",
        "tag": "button",
        "classes": ["el-button"],
        "label": "新增",
        "visible": True,
        "in_dialog": None,
        "in_row": False,
        "occurrences": 1,
    }
    item.update(overrides)
    return element_capture._build(adapter, item, 0, "device.list", set())


def test_unique_testid_becomes_a_css_locator_with_text_fallback():
    adapter = FakeAdapter(
        {
            'css=[data-testid="device-create"]': (1, True),
            "text=新增": (1, True),
        }
    )
    built = _candidate(adapter)
    assert built["selectable"] is True
    assert built["locator_type"] == "css"
    assert built["locator_value"] == '[data-testid="device-create"]'
    assert [f["kind"] for f in built["locators"]] == ["text"]
    assert built["element_key"] == "device.list.device_create"


def test_repeated_testid_is_listed_but_blocked():
    """表格行内的按钮：定位匹配 N 处，执行时必然 LOCATOR_NOT_UNIQUE。"""
    adapter = FakeAdapter({'css=[data-testid="device-edit"]': (10, True)})
    built = _candidate(adapter, testid="device-edit", tag="button", in_row=True, occurrences=10)
    assert built["selectable"] is False
    assert "SCOPE" in built["reason"]


def test_hidden_dialog_element_stays_importable():
    """弹窗没打开时元素是 display:none，但它恰恰是写用例最需要的那批。

    "唯一"不把可见性算进去，只有"当前不可见且不在弹窗里"才拦。
    """
    adapter = FakeAdapter({'css=[data-testid="device-form-submit"]': (1, False)})
    built = _candidate(adapter, testid="device-form-submit", in_dialog="新增设备")
    assert built["unique"] is True
    assert built["selectable"] is True
    assert built["visible"] is False
    assert "SCOPE dialog" in built["reason"]


def test_hidden_non_dialog_element_is_blocked():
    adapter = FakeAdapter({'css=[data-testid="ghost"]': (1, False)})
    built = _candidate(adapter, testid="ghost")
    assert built["selectable"] is False


def test_non_unique_fallback_is_dropped():
    """备用定位不唯一就是埋伏：上一批 34 条候选里 18 条命中 2 个以上。"""
    adapter = FakeAdapter(
        {
            'css=[data-testid="device-search"]': (1, True),
            "text=搜索": (2, True),
        }
    )
    built = _candidate(adapter, testid="device-search", label="搜索")
    assert built["locators"] == []


def test_group_collapses_same_testid_into_one_candidate():
    raw = [
        {"testid": "device-edit", "tag": "button", "visible": True},
        {"testid": "device-edit", "tag": "button", "visible": True},
        {"testid": None, "tag": "button", "visible": True},
    ]
    merged = element_capture._group(raw)
    assert len(merged) == 2
    assert merged[0]["occurrences"] == 2
    assert merged[1]["occurrences"] == 1


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------

def _scan_shaped(name="device-create", **overrides):
    payload = {
        "testid": name,
        "name": name,
        "element_key": f"device.list.{name.replace('-', '_')}",
        "label": "新增",
        "tag": "button",
        "control_type": "button",
        "allowed_actions": ["CLICK", "WAIT", "ASSERT", "HOVER"],
        "locator_type": "css",
        "locator_value": f'[data-testid="{name}"]',
        "locators": [{"priority": 2, "kind": "text", "value": "新增"}],
        "unique": True,
        "selectable": True,
        "occurrences": 1,
        "visible": True,
        "in_dialog": None,
        "in_row": False,
        "disabled": False,
        "reason": None,
    }
    payload.update(overrides)
    return payload


def test_import_is_idempotent_by_name(client, assets):
    pid, page_id = assets["project"]["id"], assets["page"]["id"]
    body = {"page_id": page_id, "items": [_scan_shaped()]}

    first = client.post(f"/api/v1/projects/{pid}/elements/import", json=body, headers=assets["headers"])
    assert first.status_code == 200, first.json
    assert first.json["data"]["created"] == 1

    second = client.post(f"/api/v1/projects/{pid}/elements/import", json=body, headers=assets["headers"])
    assert second.status_code == 200, second.json
    assert second.json["data"]["created"] == 0
    assert second.json["data"]["updated"] == 1

    listed = client.get(f"/api/v1/pages/{page_id}/elements", headers=assets["headers"]).json["data"]
    names = [item["name"] for item in listed["items"]]
    assert names.count("device-create") == 1
    assert "Input" in names  # 夹具里已有的元素没被动过


def test_import_keeps_extra_scan_metadata_out_of_the_model(client, assets):
    """候选带着 testid / reason / occurrences 这些给人看的字段，导入时剪掉，不该 400。"""
    pid, page_id = assets["project"]["id"], assets["page"]["id"]
    body = {"page_id": page_id, "items": [_scan_shaped("device-export", locator_value='[data-testid="device-export"]')]}
    res = client.post(f"/api/v1/projects/{pid}/elements/import", json=body, headers=assets["headers"])
    assert res.status_code == 200, res.json
    assert res.json["data"]["created"] == 1


def test_import_rejects_bad_actions_per_item_not_whole_request(client, assets):
    """一条不合法的候选不该把整批导入打回去：跳过它，其余照常落库。"""
    pid, page_id = assets["project"]["id"], assets["page"]["id"]
    good = _scan_shaped("device-search", locator_value='[data-testid="device-search"]')
    bad = _scan_shaped("device-table", control_type="text", allowed_actions=["SELECT"])
    res = client.post(
        f"/api/v1/projects/{pid}/elements/import",
        json={"page_id": page_id, "items": [good, bad]},
        headers=assets["headers"],
    )
    assert res.status_code == 200, res.json
    data = res.json["data"]
    assert data["created"] == 1
    assert data["skipped"] == 1
    assert data["rejected"][0]["name"] == "device-table"


def test_scan_without_profile_reports_instead_of_crashing(client, assets):
    """项目没配 Profile 时扫描要给出明确错误，不能 500。"""
    pid, page_id = assets["project"]["id"], assets["page"]["id"]
    res = client.post(
        f"/api/v1/projects/{pid}/elements/scan",
        json={"page_id": page_id, "role": "administrator"},
        headers=assets["headers"],
    )
    assert res.status_code in {400, 409}
    assert res.json["code"] in {"PROFILE_MISSING", "PROFILE_INCOMPLETE", "ROLE_NOT_BOUND"}


def test_scan_rejects_unknown_page(client, assets):
    pid = assets["project"]["id"]
    res = client.post(
        f"/api/v1/projects/{pid}/elements/scan",
        json={"page_id": 999999, "role": "administrator"},
        headers=assets["headers"],
    )
    assert res.status_code == 404


def test_pick_session_unknown_is_404(client, assets):
    pid = assets["project"]["id"]
    res = client.get(f"/api/v1/projects/{pid}/elements/pick/deadbeef", headers=assets["headers"])
    assert res.status_code == 404


def test_snapshot_list_feeds_the_case_form(client, assets):
    """用例表单的「场景快照」要能选。

    没有这条接口，快照名只能靠人记：写错不会在保存时报错，而是提交任务、租环境、
    restore 时才发现快照不存在——那时已经排了队。
    """
    pid = assets["project"]["id"]
    res = client.get(f"/api/v1/projects/{pid}/snapshots", headers=assets["headers"])
    assert res.status_code == 200
    assert "items" in res.json["data"]


# ---------------------------------------------------------------------------
# 状态枚举探测
# ---------------------------------------------------------------------------

def test_state_probe_requires_a_datasource(client, assets):
    pid = assets["project"]["id"]
    res = client.post(
        f"/api/v1/projects/{pid}/state-probe",
        json={"table": "asset_loan", "column": "loan_status", "expected": ["SUBMITTED"]},
        headers=assets["headers"],
    )
    assert res.status_code in {400, 409}
    assert res.json["code"] in {"VALIDATION_ERROR", "DATASOURCE_INCOMPLETE"}


def test_state_probe_rejects_identifier_injection(client, assets):
    pid = assets["project"]["id"]
    for table in ["asset_loan; drop table x", "asset loan", "ASSET_LOAN", "`asset_loan`"]:
        res = client.post(
            f"/api/v1/projects/{pid}/state-probe",
            json={"table": table, "column": "loan_status"},
            headers=assets["headers"],
        )
        assert res.status_code == 400, table
