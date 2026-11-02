from pathlib import Path

from sqlalchemy.dialects import mysql

from platform_app.models import db

ROOT = Path(__file__).resolve().parents[1]


def main():
    output = [
        "# 数据字段字典与 ER",
        "",
        "由 SQLAlchemy 元数据生成，与 Alembic 迁移 head f20261102_p1 一致。MySQL InnoDB/utf8mb4；DATETIME(6) 保存 UTC 微秒时间；外键不级联删除历史。JSON 字段结构由 API 和关键字 Schema 约束。",
        "",
        "```mermaid",
        "erDiagram",
    ]
    for table in db.metadata.tables.values():
        for fk in sorted(table.foreign_keys, key=lambda item: item.target_fullname + item.parent.name):
            output.append(f"  {fk.column.table.name} ||--o{{ {table.name} : {fk.parent.name}")
    output += ["```", ""]
    for table in db.metadata.tables.values():
        output += [
            f"## {table.name}",
            "",
            "| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |",
            "| --- | --- | --- | --- | --- |",
        ]
        for col in table.columns:
            constraints = ["PK"] if col.primary_key else []
            if col.unique:
                constraints.append("UNIQUE")
            constraints += [
                f"FK {fk.target_fullname}"
                for fk in sorted(col.foreign_keys, key=lambda item: item.target_fullname)
            ]
            default = (
                str(col.default.arg)
                if col.default is not None and not callable(col.default.arg)
                else ("应用 UTC/JSON 默认" if col.default is not None else "—")
            )
            output.append(
                f"| {col.name} | {col.type.compile(dialect=mysql.dialect())} | {'是' if col.nullable else '否'} | {', '.join(constraints) or '—'} | {default} |"
            )
        output += [
            "",
            "索引："
            + "; ".join(
                f"{idx.name}({', '.join(x.name for x in idx.columns)})"
                for idx in sorted(table.indexes, key=lambda item: item.name)
            ),
            "",
            "复合唯一："
            + "; ".join(
                ", ".join(x.name for x in cons.columns)
                for cons in sorted(table.constraints, key=lambda item: item.name or str(item.columns))
                if cons.__class__.__name__ == "UniqueConstraint"
            ),
            "",
        ]
    output += [
        "秘密字段：user.password_hash 仅 Argon2id；auth_session.refresh_jti_hash 仅令牌标识哈希；secret_config.ciphertext 为 AES-256-GCM 密文且不出 API。task.snapshot/task_case.snapshot/step_result.snapshot 不保存秘密明文。",
        "",
        "软删除：project/page/page_state/element/test_case/step_template 使用 enabled=false；当前引用阻止删除。模板展开为目标用例独立步骤。历史结果通过不可变快照显示，不从当前资产表回建。RunLog按source、actor_id、task_id和request_id追溯，不存请求密码/Token/头/查询串。",
    ]
    (ROOT / "docs/DATA_DICTIONARY.md").write_text("\n".join(output), encoding="utf-8")
    print("Exported field dictionary and ER")


if __name__ == "__main__":
    main()
