"""关键字目录与中文帮助文档拼装模块（keyword_help.py）。

职责概述：
加载 keyword_help.json 内置的 20 个关键字使用场景、参数说明与示例，并与数据库中的关键字启停状态及 JSON Schema 合并后返回前端。
"""

import json
from pathlib import Path

HELP = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))


# 关键字管理 · 组装目录条目
# row 提供当前配置。以 row.code 取出参数结构和使用示例，编辑器和帮助面板可共用一次查询的返回值。
def keyword_view(row):
    from .contracts import DESCRIPTIONS, KEYWORD_SCHEMAS
    from .models import public

    data = public(row)
    if row.code == "LOGIN" and row.description == "按逻辑角色登录；账号、字段与成功标志由项目 Profile 决定。":
        data["description"] = DESCRIPTIONS["LOGIN"]
    return {**data, "schema": KEYWORD_SCHEMAS[row.code], "help": HELP[row.code]}
