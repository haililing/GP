# -*- coding: utf-8 -*-
"""P12：共用基础设施（登录 / 菜单 / 受控文件命名空间）回归。

B 退役后，共用 `sys_*`、登录、菜单、文件上传仍然被 A 使用；「没改共用代码所以必然没影响」
不是证据。这里用 A 的真实页面链路逐角色登录、取真实菜单、按真实路径探测受控文件命名空间。

角色只挑有代表性的：admin（无业务权）、教师/学生（使用侧）、实验室负责人（运行协调）、
维修（指派执行）、学院/学校经办与审批（管理与审批）、采购、财务、安全检查、审计。
"""
from __future__ import annotations

import json

import pytest
import requests

from scripts.verify.sut_a_redesign.client import biz_code, error_code

pytestmark = pytest.mark.p12

# 别名 -> 期望在菜单里能看到的最小 A 路由片段
ROLE_ROUTES = {
    "admin": ["/asset"],
    "teacher01": ["/asset"],
    "student01": ["/asset"],
    "lab_manager01": ["/asset"],
    "technician01": ["/maintenance"],
    "clerk101": ["/asset"],
    "appr101": ["/asset"],
    "schclerk": ["/asset"],
    "schappr": ["/asset"],
    "procure": ["/asset"],
    "finance": ["/asset"],
    "inspector": ["/asset"],
    "auditor01": ["/asset"],
}


def _collect_routes(nodes, out):
    for node in nodes or []:
        path = node.get("path") or ""
        name = node.get("name") or ""
        out.append((path, name))
        _collect_routes(node.get("children") or [], out)


def test_shared_infra_login_menu_regression(client, runtime):
    """每个岗位都能真实登录并拿到菜单；菜单路径/路由名不重复，B 的入口不再出现。"""
    failures = []
    seen_paths = {}
    for alias, expected in ROLE_ROUTES.items():
        client.forget(alias)
        try:
            client.login_as(alias)
        except AssertionError as exc:
            failures.append(f"{alias} 登录失败：{exc}")
            continue
        status, body = client.api_as(alias, "GET", "/getRouters")
        if status != 200 or biz_code(body) != 200:
            failures.append(f"{alias} /getRouters HTTP {status} code={biz_code(body)} "
                            f"errorCode={error_code(body)}")
            continue
        data = (body or {}).get("data") or []
        routes = []
        _collect_routes(data, routes)
        paths = [path for path, _ in routes]
        if not paths:
            failures.append(f"{alias} 菜单为空")
            continue
        for fragment in expected:
            if not any(path.startswith(fragment) for path in paths):
                failures.append(f"{alias} 菜单缺 {fragment}：{sorted(set(paths))[:10]}")
        # B 退役：不允许再出现 /share、/safety(B) 顶级入口；A 的安全页在 /asset/safety
        bad = [path for path in paths
               if path in ("/share", "/safety") or path.startswith("/share/")
               or path.startswith("/safety/")]
        if bad:
            failures.append(f"{alias} 仍有 B 入口：{bad[:5]}")
        # 同级重复路径 / 重复路由名会让侧栏出现两个同功能入口
        for path in set(paths):
            seen_paths.setdefault(path, []).append(alias)
        names = [name for _, name in routes if name]
        duplicated_names = sorted({name for name in names if names.count(name) > 1})
        if duplicated_names:
            failures.append(f"{alias} 出现重复路由名：{duplicated_names[:5]}")
    assert not failures, "\n".join(failures)


def _served_bytes(resp):
    """HTTP 200 + 真实文件字节才算泄露。

    RuoYi 的错误响应是 HTTP 200 + `{"code":401,"msg":...}`；把它直接当「200 有内容」会把
    「鉴权拒绝」误判成「泄露」，也会掩盖真正的文件直出。所以这里必须看 Content-Type 与 code。
    """
    content_type = (resp.headers.get("Content-Type") or "").lower()
    if resp.status_code != 200 or not resp.content:
        return 0
    if "application/json" in content_type:
        try:
            body = json.loads(resp.text)
        except ValueError:
            return 0
        if isinstance(body, dict) and body.get("code") not in (None, 200):
            return 0
        return len(resp.content)
    return len(resp.content)


def test_shared_infra_profile_namespace_not_public(runtime):
    """受控文件命名空间不能匿名直出（历史 /profile 静态目录与通用下载旁路都算）。"""
    base = runtime.base_url.rstrip("/")
    probes = [
        f"{base}/profile/asset/1/00000000000000000000000000000000.pdf",
        f"{base}/profile/secure/asset/1/00000000000000000000000000000000.pdf",
        f"{base}/profile/%61sset/1/00000000000000000000000000000000.pdf",
        f"{base}/profile/safety/1/00000000000000000000000000000000.png",
        f"{base}/profile/inventory/1/00000000000000000000000000000000.png",
    ]
    problems = []
    for url in probes:
        resp = requests.get(url, timeout=10)
        served = _served_bytes(resp)
        if served:
            problems.append(f"{url} 匿名拿到 {served} 字节")
    resource = requests.get(
        f"{base}/common/download/resource",
        params={"resource": "/profile/asset/1/00000000000000000000000000000000.pdf"},
        timeout=10,
    )
    if _served_bytes(resource):
        problems.append("/common/download/resource 旁路可读受控命名空间")
    assert not problems, "\n".join(problems)
