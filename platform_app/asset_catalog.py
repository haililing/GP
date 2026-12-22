"""可选的设备资产系统资源模板。仅写入当前空项目，不含账号、环境或用例。"""

import json
from pathlib import Path

from .validation import validate_element
from .contracts import ElementInput, LoginPaths, PageInput
from .models import Element, Page, ProjectProfile, db


def install(project_id):
    catalog = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf8"))

    def page(path, name, menus=None):
        key = path.strip("/").replace("/", "_").replace("-", "_")
        data = PageInput(path=path, name=name, menu_labels=menus, page_key=key)
        row = Page(project_id=project_id, **data.model_dump())
        db.session.add(row)
        db.session.flush()
        return row

    def control(owner, name, locator, kind="text", key=None, sensitive=False, **business):
        action = {"input": "INPUT", "button": "CLICK", "element_select": "SELECT"}.get(kind)
        data = ElementInput(
            name=name,
            element_key=key,
            control_type=kind,
            locator_type="xpath" if locator.startswith("//") else "css",
            locator_value=locator,
            sensitive=sensitive,
            business=business,
            allowed_actions=([action] if action else []) + ["WAIT", "ASSERT"],
        )
        validate_element(data.model_dump())
        db.session.add(
            Element(project_id=project_id, page_id=owner.id, **data.model_dump(exclude={"locators"}))
        )

    login = page("/login", "登录页")
    control(login, "账号", 'input[placeholder="账号"]', "input", "user", True)
    control(login, "密码", 'input[placeholder="密码"]', "input", "pass", True)
    control(login, "登录", ".login-form button", "button", "submit")
    home = page("/index", "工作台", {role: "工作台" for item in catalog.values() for role in item["menus"]})
    control(home, "我的工作台", '//*[normalize-space(text())="我的工作台"]', key="welcome")
    for path, item in catalog.items():
        repair = path == "/maintenance/order"
        owner = page(path, "维修工单" if repair else next(iter(item["menus"].values())), item["menus"])
        selector = f'[data-testid="{item["table"]}"]' if item["table"] else ".app-main .el-table"
        control(
            owner,
            "工单列表" if repair else owner.name + "列表",
            selector,
            region="查询结果",
            columns=item["columns"],
        )
        for name, kind in item["fields"].items():
            root = '//form[contains(@class,"el-form--inline")]'
            field = f'{root}//div[*[contains(@class,"el-form-item__label") and normalize-space(.)="{name}"]]'
            if kind == "button":
                control(owner, name, f'{root}//button[normalize-space(.)="{name}"]', "button", region="筛选区")
            elif kind == "check":
                control(
                    owner,
                    name,
                    f'{root}//label[contains(@class,"el-checkbox") and normalize-space(.)="{name}"]',
                    "button",
                    region="筛选区",
                    checkbox=True,
                )
            elif kind == "input":
                control(owner, name, field + '//input[contains(@class,"el-input__inner")]', "input", region="筛选区")
            else:
                choices = (
                    [
                        "待受理（待初诊）",
                        "初诊中",
                        "待费用审批",
                        "待指派维修人",
                        "已指派（待开始维修）",
                        "维修中",
                        "待验收",
                        "返工中（验收退回）",
                        "已完成",
                        "无法修复（已提处置建议）",
                        "已取消",
                    ]
                    if repair and name == "状态"
                    else []
                )
                control(
                    owner,
                    name,
                    field + '//div[contains(concat(" ",normalize-space(@class)," ")," el-select ")]',
                    "element_select",
                    region="筛选区",
                    choices=choices,
                    remote=name == "设备",
                )
        if repair:
            control(owner, "报修登记", '[data-testid="action-REPORT"]', "button", region="工单操作")
    profile = ProjectProfile.query.filter_by(project_id=project_id).first()
    if profile is None:
        profile = ProjectProfile(project_id=project_id)
        db.session.add(profile)
    if not profile.login_strategy:
        profile.login_strategy = LoginPaths().model_dump()
    return len(catalog) + 2
