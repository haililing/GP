"""关键字管理员附加约束策略模块（keyword_policy.py）。

职责概述：
允许平台管理员在内置 JSON Schema 基础上收紧各关键字的分类、禁用参数分支、单字段最大字面长度与自定义超时上限，并在步骤保存及任务提交阶段统一执行拦截（enforce）。
"""

from .contracts import KEYWORD_SCHEMAS, KeywordPolicy
from .errors import AppError
from .models import PlatformExecutionConfig, db


def settings_row(lock=False):
    return db.session.get(PlatformExecutionConfig, 1, with_for_update=lock, populate_existing=lock)


def policies():
    row = settings_row()
    return row.config.get("keyword_policies", {}) if row else {}


# 默认分类只用于界面分组，执行时始终使用稳定的关键字编码。
def category(code):
    for name, group in (
        ("导航与会话", ("OPEN", "OPEN_PAGE", "LOGIN", "FRAME", "SCOPE", "TAB")),
        ("页面交互", ("CLICK", "INPUT", "SELECT", "UPLOAD", "HOVER", "SCROLL")),
        ("等待与断言", ("WAIT", "ASSERT", "WAIT_NETWORK", "ASSERT_DB")),
    ):
        if code in group:
            return name
    return "数据操作"


# 关键字管理 · 提取可配置选项
# 从参数定义中查找可枚举的分支字段。返回字段名和可选值，供设置页显示、保存时核对。
def choices(code):
    # 每种操作都有固定的参数规则。遍历分支是为了找出管理员可以限制的选项，
    # 比如等待条件和下拉选择方式。
    schema = KEYWORD_SCHEMAS[code]
    for field in ("kind", "by", "mode", "source", "action"):
        values = []
        for branch in schema.get("oneOf", [schema]):
            spec = branch.get("properties", {}).get(field, {})
            values.extend(spec.get("enum", []))
            if "const" in spec:
                values.append(spec["const"])

        # 只有多个候选值时才有选择的意义。排序后的结果也能让同一套选项在界面上稳定显示。
        if len(values) > 1:
            return field, sorted(set(values))
    return None, []


# 关键字管理 · 写入附加限制
# 策略和运行参数共用配置行。加锁后只替换当前关键字，保留其他动作的设置。
def update_policy(code, policy):
    row = settings_row(lock=True)
    _, options = choices(code)

    # excluded 把禁用项转为集合，方便检查选择是否属于这个关键字支持的选项。
    excluded = set(policy["excluded"])
    policy["category"] = policy["category"].strip()
    if not policy["category"] or (excluded and not excluded < set(options)):
        raise AppError("INVALID_POLICY", "分类不能为空，且必须保留至少一种有效参数选项")
    existing = row.config.get("keyword_policies", {})

    # 先展开已有配置，再覆盖当前关键字的策略。直接替换整份配置会误删浏览器和超时等其他设置。
    row.config = {**row.config, "keyword_policies": {**existing, code: policy}}


# 附加策略未配置时仍返回默认分类，保证新关键字在目录和编辑器中具有一致的展示结构。
def describe(code, rules):
    field, values = choices(code)
    policy = rules.get(code) or KeywordPolicy(category=category(code)).model_dump()
    return {"policy": policy, "choice_field": field, "choice_values": values}


# 关键字管理 · 应用步骤限制
# 测试关键字目录管理设定的附加限制在服务端逐步检查，直接提交步骤也必须满足选项、文本长度和超时约束。
def enforce(step, rule):
    if not rule or not step["enabled"]:
        return
    code, params = step["keyword_code"], step["params"]
    field, _ = choices(code)

    # 报错时带上步骤号，用户才能从一长串配置中定位到具体的一行。
    prefix = f"第 {step['step_no']} 步 {code}："
    if field and params.get(field) in rule["excluded"]:
        raise AppError("KEYWORD_POLICY", prefix + "该参数选项已被管理员禁用")

    # 文字长度限制只针对实际文字输入。凭据引用等结构化内容需要走各自的校验规则。
    limit = rule["max_literal_length"]
    if limit and any(isinstance(v, str) and len(v) > limit for v in params.values()):
        raise AppError("KEYWORD_POLICY", prefix + f"单个文本参数不能超过 {limit} 字符")
    timeout = rule["max_timeout_ms"]
    if timeout and (step.get("timeout_ms") or 0) > timeout:
        raise AppError("KEYWORD_POLICY", prefix + f"自定义步骤超时不能超过 {timeout} 毫秒")
