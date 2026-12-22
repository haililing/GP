"""能力盘点：把"能力齐不齐"变成一张可复现的表，而不是一句印象。

**为什么需要它**：交接文档里的能力表是某一刻的快照，而"下一轮要做最后一步"这件事
建立在一个判断上——写用例需要的每个零件都真的能转。零件缺一个，最后一步就会卡在半路，
而那时已经写了十条用例。

它检查的是**前置条件**，不是功能本身：

1. 20 个关键字是否"一次落四处"（库 / Schema / 执行器 / 帮助文本）——缺一处就是半个功能；
2. 参数 Schema 的形状是否都在前端认识的六种里——认不出的形状 = 界面配不出来；
3. 项目资产是否完整（页面 / 元素 / 角色 / 凭据 / Profile / 数据源 / 清理范围）；
4. 每个逻辑角色**真的能登录**（共用一次浏览器会话，逐角色切）；
5. 只读数据源能查、清理能 dry-run、状态探测能出结果；
6. 采集能力能扫出东西（本轮的入口）；
7. 报告与证据端点是否注册。

用法：`.venv\\Scripts\\python.exe scripts\\dev\\audit_capabilities.py --project 17`
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from platform_app.factory import ROOT as APP_ROOT, create_app  # noqa: E402

# 前端 schema.ts 认识的六种字段形状。关键字参数超出这六种就配不出来。
KNOWN_SHAPES = {
    "string",
    "integer",   # 前端 describe() 把 integer 与 number 都渲染成数字输入
    "number",
    "boolean",
    "enum",
    "object",
    "array",
}


def shapes_of(schema, depth=0):
    """粗粒度收集一个 JSON Schema 里出现过的类型，用于判断"前端认不认"。"""
    found = set()
    if not isinstance(schema, dict) or depth > 6:
        return found
    for key in ("type",):
        value = schema.get(key)
        if isinstance(value, str):
            found.add(value)
        elif isinstance(value, list):
            found.update(item for item in value if item != "null")
    for keyword in ("oneOf", "anyOf", "allOf"):
        for item in schema.get(keyword) or []:
            found |= shapes_of(item, depth + 1)
    if "properties" in schema:
        found.add("object")
        for item in (schema.get("properties") or {}).values():
            found |= shapes_of(item, depth + 1)
    if "items" in schema:
        found.add("array")
        found |= shapes_of(schema.get("items") or {}, depth + 1)
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=17)
    parser.add_argument("--page", type=int, default=33)
    parser.add_argument("--skip-login", action="store_true")
    args = parser.parse_args()

    cfg = json.loads((APP_ROOT / ".local/config.json").read_text(encoding="utf-8"))
    app = create_app(
        {
            "SQLALCHEMY_DATABASE_URI": cfg["database_url"],
            "STORAGE_ROOT": str(APP_ROOT / ".local/storage"),
        }
    )

    from platform_app import datasource, element_capture, state_probe
    from platform_app.cleanup import CleanupError, config_of, run as cleanup_run
    from platform_app.contracts import KEYWORD_SCHEMAS
    from platform_app.keyword_help import HELP
    from platform_app.models import (
        Element,
        Keyword,
        Page,
        ProjectProfile,
        RoleBinding,
        SecretConfig,
        db,
    )
    from platform_app.worker.engine import Engine
    from platform_app.worker.verification import browser_page

    verdict = []

    def check(name, value, ok):
        verdict.append((name, value, bool(ok)))

    with app.app_context():
        # 1. 关键字四处齐全
        db_codes = {row.code for row in db.session.scalars(db.select(Keyword)).all()}
        engine_codes = set(Engine.EXECUTORS)
        schema_codes = set(KEYWORD_SCHEMAS)
        help_codes = set(HELP)
        check("关键字：库 / 执行器 / Schema / 帮助 一致（四处）",
              f"{len(db_codes)}/{len(engine_codes)}/{len(schema_codes)}/{len(help_codes)}",
              db_codes == engine_codes == schema_codes == help_codes and len(db_codes) == 20)

        # 2. 参数形状都在前端认识的范围里
        unknown = {}
        for code, schema in KEYWORD_SCHEMAS.items():
            shapes = shapes_of(schema)
            extra = shapes - KNOWN_SHAPES - {"null"}
            if extra:
                unknown[code] = sorted(extra)
        check("参数 Schema 形状可被前端投影", unknown or "全部 6 种内", not unknown)

        # 3. 项目资产
        pages = db.session.scalars(db.select(Page).where(Page.project_id == args.project)).all()
        elements = db.session.scalars(
            db.select(Element).where(Element.project_id == args.project)
        ).all()
        roles = db.session.scalars(
            db.select(RoleBinding).where(RoleBinding.project_id == args.project)
        ).all()
        profile = db.session.scalar(
            db.select(ProjectProfile).where(ProjectProfile.project_id == args.project)
        )
        check("页面 / 元素 / 逻辑角色", f"{len(pages)} 页 / {len(elements)} 元素 / {len(roles)} 角色",
              pages and len(elements) > 100 and len(roles) >= 4)
        strategy = (profile.login_strategy if profile else {}) or {}
        check("登录策略四要素", sorted(strategy), {"page", "username", "password", "submit", "success"} <= set(strategy))
        missing_secret = []
        for role in roles:
            for suffix in (".username", ".password"):
                hit = db.session.scalar(
                    db.select(SecretConfig).where(
                        SecretConfig.project_id == args.project,
                        SecretConfig.name == role.secret_name + suffix,
                    )
                )
                if hit is None:
                    missing_secret.append(role.role_key + suffix)
        check("每个角色的凭据都配全", missing_secret or f"{len(roles)} 个角色 × 2", not missing_secret)

        raw_ds = (profile.datasource if profile else None) or {}
        ds_config = datasource.config_of(raw_ds)
        check("只读数据源已启用", f"{ds_config['database']}@{ds_config['host']}" if ds_config else "未启用",
              ds_config is not None)
        if ds_config:
            secret = db.session.scalar(
                db.select(SecretConfig).where(
                    SecretConfig.project_id == args.project,
                    SecretConfig.name == raw_ds.get("secret_name"),
                )
            )
            from platform_app.security import decrypt_secret

            password = decrypt_secret(secret) if secret else ""
            try:
                rows = datasource.query(ds_config, password, "SELECT COUNT(*) AS n FROM asset_device")
                check("数据源能查", rows[0]["n"], True)
            except Exception as exc:  # noqa: BLE001
                check("数据源能查", type(exc).__name__, False)

            # 4. 清理能干跑
            conf = config_of(profile.cleanup if profile else None)
            check("清理范围已声明", conf["tables"], bool(conf["tables"]))
            if conf["tables"]:
                try:
                    result = cleanup_run(
                        ds_config,
                        password,
                        [{"table": conf["tables"][0], "where": "asset_code like 'PH2_%'"}],
                        conf["tables"],
                        dry_run=True,
                        max_rows=conf["max_rows"],
                    )
                    check("清理能 dry-run（PH2_%）", result["results"][0]["matched"], True)
                except CleanupError as exc:
                    check("清理能 dry-run（PH2_%）", exc.code, False)

        # 5. 状态探测
        try:
            probe = state_probe.run(args.project, "asset_loan", "loan_status", [], 200)
            check("状态枚举探测", f"{probe['distinct']} 个取值 / {probe['total']} 行", probe["distinct"] > 0)
        except Exception as exc:  # noqa: BLE001
            check("状态枚举探测", type(exc).__name__, False)

    # 6. 每个角色真的能登录（共用一次浏览器，逐角色切）
    if not args.skip_login:
        with app.app_context():
            role_keys = [row.role_key for row in db.session.scalars(
                db.select(RoleBinding).where(RoleBinding.project_id == args.project).order_by(RoleBinding.role_key)
            ).all()]
            env = element_capture.environment_of(args.project)
            steps = {role: element_capture._login_step(args.project, role) for role in role_keys}
        failed = []
        started = time.monotonic()
        # app context 必须包住整段：`secret_by_id` 每一步都要查 SecretConfig，
        # 出了 context 第一条 SQL 就报 Working outside of application context
        # （第一次跑这个盘点就是 0/8、1 秒全挂，而手动单独跑 8/8 全过）。
        with app.app_context(), browser_page() as page:
            engine = Engine(page, env, lambda: None, time.monotonic() + 600, element_capture.secret_by_id,
                            upload_root=None)
            for role in role_keys:
                try:
                    engine.execute(steps[role], 45000)
                except Exception as exc:  # noqa: BLE001
                    failed.append(f"{role}:{type(exc).__name__}:{str(exc)[:60]}")
        check(
            "每个角色都能登录（真浏览器）",
            f"{len(role_keys) - len(failed)}/{len(role_keys)}，{int(time.monotonic() - started)}s",
            not failed,
        )

    # 7. 采集能力
    with app.app_context():
        try:
            scan = element_capture.scan(args.project, args.page, "administrator")
            check("元素扫描", f"{scan['stats']['candidates']} 条候选 / {scan['stats']['selectable']} 可导入",
                  scan["stats"]["selectable"] > 0)
        except Exception as exc:  # noqa: BLE001
            check("元素扫描", type(exc).__name__, False)

        from platform_app.models import Environment

        envs = db.session.scalars(db.select(Environment).where(Environment.project_id == args.project)).all()
        check("环境池", ", ".join(f"{e.code}={e.status}" for e in envs) or "空", bool(envs))

    # 8. 端点注册（报告与证据）
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    wanted = [
        "/api/v1/tasks/<int:row_id>/results",
        "/api/v1/tasks/<int:row_id>/evidence",
        "/api/v1/tasks/<int:row_id>/findings",
        "/api/v1/projects/<int:row_id>/state-probe",
        "/api/v1/projects/<int:row_id>/elements/scan",
        "/api/v1/projects/<int:row_id>/elements/import",
        "/api/v1/projects/<int:row_id>/elements/pick/start",
        "/api/v1/projects/<int:row_id>/cleanup",
    ]
    missing = [rule for rule in wanted if rule not in rules]
    check("关键端点都已注册", missing or f"{len(wanted)} 个", not missing)

    print("\n=== 能力盘点 ===")
    for name, value, ok in verdict:
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {value}")
    failed = [name for name, _, ok in verdict if not ok]
    print(f"\n结论：{'能力齐了' if not failed else '还缺：' + '、'.join(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())


