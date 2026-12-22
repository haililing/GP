"""平台 MySQL 关系数据模型定义（models.py）。

职责概述：
定义全平台五大核心表簇的 ORM 模型与公共序列化方法（public）：
1. 认证与项目协作：Role、User、AuthSession、Project、ProjectMember、EnvironmentConfig、PlatformExecutionConfig；
2. 页面与元素资源库：ProjectProfile、Term、RoleBinding、Page、PageState、Element、ElementLocator、Dataset、DatasetRow；
3. 测试用例与历史版本：Keyword、StepTemplate、TestCase、TestCaseStep、CaseVersion、CaseDependency、Suite、SuiteCase；
4. 任务快照与执行证据：Task、TaskCase、CaseResult、StepResult、Artifact、RunLog、RegressionSchedule、RegressionRun；
5. 隔离环境池、质量与需求：Environment、Snapshot、EnvironmentLease、Finding、VisualBaseline、VisualDiff、PerfSample、Defect、AuthzEndpoint、Requirement、CaseRequirement。
"""

from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME

db = SQLAlchemy(session_options={"expire_on_commit": False})


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(db.Model):
    # 抽象公共基类：为各业务实体表统一提供自增整型主键 id 与微秒级 UTC 创建时间 created_at。
    __abstract__ = True
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(DATETIME(fsp=6), nullable=False, default=now, index=True)


# region 平台用户与登录会话
# 角色决定平台权限。账号可同时拥有多个登录会话，单次退出只需撤销对应的 AuthSession。
class Role(db.Model):
    code = db.Column(db.String(20), primary_key=True)
    name = db.Column(db.String(60), nullable=False)


# 用户与权限管理使用平台账号的 role 和 enabled。登录被测应用时另按项目绑定业务角色，两套身份互不替代。
class User(Base):
    # username 需要唯一，登录时才能通过名称找到一个确定的账号。
    # 其他表通常通过账号的数字主键建立关联。
    username = db.Column(db.String(80), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), db.ForeignKey("role.code"), nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


# 同一用户可以有多次登录记录，退出或失效针对会话处理。
class AuthSession(db.Model):
    id = db.Column(db.String(36), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    refresh_jti_hash = db.Column(db.String(64), nullable=False)

    # revoked 表示当前登录会话已被撤销，和整个用户账号被停用影响的范围不同。
    revoked = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(DATETIME(fsp=6), nullable=False, default=now)
    expires_at = db.Column(DATETIME(fsp=6), nullable=False)
# endregion


# region 项目归属、成员与环境配置
# 测试项目管理以 Project 为归属边界。owner_id 记录所有者，协作者的权限由 ProjectMember 单独保存。
class Project(Base):
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    # 这套项目测的是哪个被测系统（A 资产维修 / B 共享安全 / VARIANT 变体 / SELFCHECK 自证）。
    # 原来只能靠名字分辨，而 #44/#45/#17 三个项目名字几乎一样——左栏看一眼分不出谁是谁。
    sut_key = db.Column(db.String(16), nullable=False, default="A", server_default="A")
    # 默认环境代号：卡片上直接显示，不用点进去才知道这套用例打的是哪一台
    env_code = db.Column(db.String(32), nullable=False, default="", server_default="")
    # 归档 = 从左栏收起但历史与证据全留。停用（enabled）表达"不能跑"，归档表达"不想看见"
    archived_at = db.Column(DATETIME(fsp=6), nullable=True)


# 一条成员关系回答“谁在这个项目中承担什么职责”，与平台全局角色分开。
class ProjectMember(Base):
    """项目里的额外协作者。

    **不回填 owner**：`Project.owner_id` 是唯一所有者的事实来源，两处都能表达"谁是 owner"
    就一定会漂移。这张表只存 editor / viewer。
    """

    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_member_project_user"),
        Index("ix_member_user", "user_id"),
    )
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    role = db.Column(db.String(16), nullable=False, default="viewer")
    added_by = db.Column(db.Integer, db.ForeignKey("user.id"))


# 项目访问配置用于拼接页面地址、检查允许来源。实际占用的运行环境由 EnvironmentLease 跟踪。
class EnvironmentConfig(Base):
    # ForeignKey 表示这个编号引用项目表的主键，
    # unique 限制同一个项目最多有一条这样的环境配置。
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, unique=True)
    base_url = db.Column(db.String(2048), nullable=False)
    allowed_origins = db.Column(db.JSON, nullable=False)
    description = db.Column(db.Text, nullable=False, default="")


# 平台运行默认值与关键字附加策略共用一份配置。更新任一部分都需保留其余键。
# 管理员维护的平台默认参数，提交时需要冻结的部分会复制进任务。
class PlatformExecutionConfig(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    config = db.Column(db.JSON, nullable=False)
# endregion


# region 界面元素 · 页面、业务角色、元素定位与关键字
# 页面记录用于维护入口路径。一个页面可以有多个可定位元素。
class Page(Base):
    menu_labels = db.Column(db.JSON, nullable=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    page_key = db.Column(db.String(96))
    purpose = db.Column(db.Text, nullable=False, default="")
    path = db.Column(db.String(2048), nullable=False, default="/")
    enabled = db.Column(db.Boolean, nullable=False, default=True)


# 项目级登录配置把角色和真实页面上的账号框、密码框等元素联系起来。
class ProjectProfile(Base):
    __table_args__ = (UniqueConstraint("project_id", name="uq_profile_project"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    variant_code = db.Column(db.String(64), nullable=False, default="DEFAULT")
    org_depth = db.Column(db.Integer, nullable=False, default=2)
    login_strategy = db.Column(db.JSON, nullable=False, default=dict)
    locator_strategy = db.Column(db.JSON, nullable=False, default=list)
    capabilities = db.Column(db.JSON, nullable=False, default=list)
    variables = db.Column(db.JSON, nullable=False, default=dict)
    quality_gate = db.Column(db.JSON, nullable=True)
    inspector_cfg = db.Column(db.JSON, nullable=True)
    # 只读数据源：ASSERT_DB / PICK_DATA 用。密码不在这里，只存 secret_name 引用。
    datasource = db.Column(db.JSON, nullable=True)
    # 项目级不变量：ASSERT_DB 的 invariants 模式逐条跑，任一不成立即产出 finding。
    invariants = db.Column(db.JSON, nullable=True)
    # 清理范围：允许按谓词删除的表。删数据是唯一不可逆的动作，"能删哪些表"
    # 必须是项目自己声明过的，不能让调用方临时决定。
    cleanup = db.Column(db.JSON, nullable=True)


class Term(Base):
    __table_args__ = (UniqueConstraint("project_id", "term_key", name="uq_term_project_key"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    term_key = db.Column(db.String(96), nullable=False)
    term_value = db.Column(db.String(190), nullable=False)
    remark = db.Column(db.String(255), nullable=False, default="")


# 角色键用于编排登录步骤。不同项目可以为同名业务角色绑定各自的账号。
class RoleBinding(Base):
    __table_args__ = (UniqueConstraint("project_id", "role_key", name="uq_role_project_key"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    role_key = db.Column(db.String(64), nullable=False)
    secret_name = db.Column(db.String(96), nullable=False)


# 界面元素 · 备用定位顺序
# 备用定位用于主定位失效时按优先级尝试，不能用来绕过多匹配歧义。
class ElementLocator(Base):
    __table_args__ = (UniqueConstraint("element_id", "priority", name="uq_locator_element_priority"),)
    element_id = db.Column(db.Integer, db.ForeignKey("element.id"), nullable=False, index=True)
    priority = db.Column(db.Integer, nullable=False, default=1)
    kind = db.Column(db.String(16), nullable=False)
    value = db.Column(db.String(1024), nullable=False)


# 将多个页面条件组合成可复用的状态规则，供步骤执行前后分别检查。
class PageState(Base):
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_state_project_code"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    page_id = db.Column(db.Integer, db.ForeignKey("page.id"), nullable=False)
    code = db.Column(db.String(80), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    purpose = db.Column(db.Text, nullable=False, default="")
    rule = db.Column(db.JSON, nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


# 界面元素 · 控件主记录
# 页面与元素管理把控件名称和主定位保存在 Element，多个步骤可通过 element_id 复用同一控件。
class Element(Base):
    # 表格列名、复选框等业务属性随控件类型变化，定位表达式仍由独立字段维护。
    business = db.Column(db.JSON, nullable=True)
    # 项目编号用于限制数据范围，页面编号表示元素在哪个页面。不同项目的同名按钮不能混用。
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    page_id = db.Column(db.Integer, db.ForeignKey("page.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    element_key = db.Column(db.String(128))
    purpose = db.Column(db.Text, nullable=False, default="")

    # control_type 表示它是什么控件，
    # locator_type 和 locator_value 表示如何在浏览器中找到它。
    control_type = db.Column(db.String(30), nullable=False)
    locator_type = db.Column(db.String(10), nullable=False)
    locator_value = db.Column(db.String(2000), nullable=False)
    # 元素可执行的动作和允许填写的内容分别校验。例如文本框可输入，但仍可能有长度上限。
    allowed_actions = db.Column(db.JSON, nullable=False)
    input_constraints = db.Column(db.JSON, nullable=False, default=dict)
    sensitive = db.Column(db.Boolean, nullable=False, default=False)
    required = db.Column(db.Boolean, nullable=False, default=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


# 关键字管理 · 目录记录与步骤关联
# 测试关键字目录管理以编码关联步骤和执行方法。说明与启停状态存入 Keyword，分类与参数限制存入平台配置。
class Keyword(db.Model):
    code = db.Column(db.String(10), primary_key=True)
    description = db.Column(db.Text, nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
# endregion


# region 测试用例 · 测试用例、步骤、数据集与套件
# 用例描述一个测试目标。真正的动作序列在 TestCaseStep 中，保存过的版本见 CaseVersion。
class TestCase(Base):
    __test__ = False
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    requires = db.Column(db.JSON, nullable=False, default=list)

    # mutates 标记这条用例是否可能改动业务数据。恢复时机还要结合任务的恢复策略判断。
    mutates = db.Column(db.Boolean, nullable=False, default=False)
    snapshot_code = db.Column(db.String(64))
    dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"))
    fixture_code = db.Column(db.String(64))
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    archived_at = db.Column(DATETIME(fsp=6), nullable=True)


# 用例版本用于撤销编辑。执行历史由 TaskCase 和 StepResult 的快照独立保留。
class CaseVersion(Base):
    """编辑前的冻结快照：用例可以随时重写，但"改坏了"必须能退回去。

    只在**写之前**存，不存"改完的样子"——最新状态永远在 `test_case` / `test_case_step` 里，
    版本表存的是历史。
    """

    __table_args__ = (Index("ix_case_version_case", "case_id", "id"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"), nullable=False)
    reason = db.Column(db.String(40), nullable=False, default="CASE_EDITED")
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    payload = db.Column(db.JSON, nullable=False)


# 数据集定义可用列，具体取值按行保存。一次任务可以对同一用例应用多行输入。
class Dataset(Base):
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_dataset_project_code"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    code = db.Column(db.String(64), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    columns = db.Column(db.JSON, nullable=False, default=list)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


# 同一套步骤可以用不同数据重复执行，每一行提供一次执行所需的参数。
class DatasetRow(Base):
    __table_args__ = (UniqueConstraint("dataset_id", "row_no", name="uq_dataset_row_no"),)
    dataset_id = db.Column(db.Integer, db.ForeignKey("dataset.id"), nullable=False, index=True)
    row_no = db.Column(db.Integer, nullable=False)
    values_json = db.Column(db.JSON, nullable=False, default=dict)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class Suite(Base):
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_suite_project_code"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    code = db.Column(db.String(64), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    enabled = db.Column(db.Boolean, nullable=False, default=True)


# 套件与用例通过关联表复用，用例内容只需维护一份。
class SuiteCase(Base):
    __table_args__ = (UniqueConstraint("suite_id", "case_id", name="uq_suite_case"),)
    suite_id = db.Column(db.Integer, db.ForeignKey("suite.id"), nullable=False, index=True)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"), nullable=False)
    sort_no = db.Column(db.Integer, nullable=False, default=0)


# case_id 是依赖方，depends_on 指向必须先通过的用例。提交时据此排序并检查环路。
# 记录用例之间的先后约束，提交时据此检查依赖和安排顺序。
class CaseDependency(Base):
    __table_args__ = (UniqueConstraint("case_id", "depends_on", name="uq_case_dependency"),)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"), nullable=False, index=True)
    depends_on = db.Column(db.Integer, db.ForeignKey("test_case.id"), nullable=False)
    var_name = db.Column(db.String(64))


# 测试用例 · 步骤顺序与资源引用
# 自动生成测试步骤与用例时沿用手工编排的存储结构。step_no 决定执行顺序，历史记录由 StepResult 的快照还原。
class TestCaseStep(Base):
    __test__ = False

    # 组合唯一约束只禁止“同一个用例出现两个第 1 步”。
    # 不同用例当然可以各自拥有第 1 步。
    __table_args__ = (UniqueConstraint("case_id", "step_no", name="uq_case_step_no"),)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"), nullable=False, index=True)
    step_no = db.Column(db.Integer, nullable=False)

    # keyword_code 负责选择执行函数，params 保存这次动作所需要的参数。
    # 相同关键字可以用不同参数重复使用。
    # 库列宽是 varchar(24)（见 t20261204_keyword_width）；这里同步，免得模型与库各说一套
    keyword_code = db.Column(db.String(24), db.ForeignKey("keyword.code"), nullable=False)
    # 步骤属于哪个浏览器会话：同名共用一份登录态，不同名 = 不同的人
    session = db.Column(db.String(16), nullable=False, default="default", server_default="default")
    # section 只用于按业务阶段汇总，例如申请、审批和归还。执行次序始终由 step_no 决定。
    section = db.Column(db.String(60))
    element_id = db.Column(db.Integer, db.ForeignKey("element.id"))
    params = db.Column(db.JSON, nullable=False)
    precondition_state_id = db.Column(db.Integer, db.ForeignKey("page_state.id"))
    expected_state_id = db.Column(db.Integer, db.ForeignKey("page_state.id"))
    timeout_ms = db.Column(db.Integer)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


# 模板保存可重复插入的步骤片段。应用时复制内容，后续修改模板不会改写已有用例。
class StepTemplate(Base):
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    steps = db.Column(db.JSON, nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


# 凭据单独保存，普通测试步骤通过引用使用，展示层不应返回凭据内容。
class SecretConfig(Base):
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_secret_project_name"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    ciphertext = db.Column(db.Text, nullable=False)
    key_version = db.Column(db.String(30), nullable=False, default="local-v1")
    enabled = db.Column(db.Boolean, nullable=False, default=True)
# endregion


# region 执行任务 · 任务快照、执行结果与证据
# 一次提交的总体记录。生命周期反映调度进度，业务是否通过还要看各用例的结果。
class Task(Base):
    # 创建者、操作类型和防重复键合起来必须唯一。两个并发请求即使同时通过应用检查，
    # 数据库也能拦住重复写入。
    __table_args__ = (
        UniqueConstraint("created_by", "operation", "idempotency_key", name="uq_task_idempotency"),
        Index("ix_task_status_created", "status", "created_at"),
    )
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    operation = db.Column(db.String(30), nullable=False, default="CREATE_TEST_RUN")
    idempotency_key = db.Column(db.String(100), nullable=False)

    # request_hash 用来比较相同防重复键对应的请求内容，
    # 避免把另一组用例误认为同一次提交。
    request_hash = db.Column(db.String(64), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default="TEST_RUN")
    repeat_count = db.Column(db.Integer, nullable=False, default=1)

    # status 记录调度阶段。一次 COMPLETED 任务仍然可能有失败步骤，
    # 业务通过率需要从结果表计算。
    status = db.Column(db.String(20), nullable=False, default="CREATED", index=True)

    # case_ids 保留用户选择的用例。重复执行或数据集展开后，
    # 一条用例可能在 TaskCase 中对应多行。
    case_ids = db.Column(db.JSON, nullable=False)
    run_id = db.Column(db.String(12), unique=True)

    # snapshot 保存当时的执行依据。后来用户编辑步骤，
    # 已经提交的这次任务仍能解释当时执行了什么。
    snapshot = db.Column(db.JSON)
    probe_result = db.Column(db.JSON)
    matrix = db.Column(db.JSON)

    # 质量门禁单列保存。例如点击和断言全部通过，但页面出现新的严重视觉问题，
    # 两个结论就会不同。
    quality_status = db.Column(db.String(8))
    quality_summary = db.Column(db.JSON)
    # 收尾时自动清理的结果。单独一列：清理失败不许参与任务结论（见 runtime.finalize）。
    cleanup = db.Column(db.JSON)

    # worker_id 回答“谁领取了任务”，
    # last_heartbeat 回答“最近一次确认它仍在工作是什么时候”。
    worker_id = db.Column(db.String(36), index=True)
    last_heartbeat = db.Column(DATETIME(fsp=6))

    # 提交到开始的间隔是排队耗时，开始到结束的间隔是执行耗时。取消时可能还没有开始时间。
    submitted_at = db.Column(DATETIME(fsp=6), index=True)
    started_at = db.Column(DATETIME(fsp=6))
    finished_at = db.Column(DATETIME(fsp=6))
    interrupted_at = db.Column(DATETIME(fsp=6))
    interrupted_reason = db.Column(db.Text)

    # 运行中点击取消先记录请求时间，Worker 在检查点停止。请求时间不等于实际结束时间。
    cancel_requested_at = db.Column(DATETIME(fsp=6))
    cancel_reason = db.Column(db.Text)
    error_code = db.Column(db.String(60))
    message = db.Column(db.Text)


# 执行任务 · 用例执行实例
# 提交测试任务时，数据行、轮次和浏览器组合可将一个用例展开为多个 TaskCase，每个实例保留自己的输入快照。
class TaskCase(Base):
    __table_args__ = (
        UniqueConstraint("task_id", "case_no", name="uq_task_case_order"),
        Index("ix_task_case_case_id", "case_id"),
    )

    # task_id 指向本次提交，case_id 指向原用例。排查一次执行要从任务查，
    # 不能仅凭用例编号判断是哪次运行。
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"))

    # case_no 表示任务内执行顺序，repeat_no 表示第几轮。
    # case_run_id 用于准确标识展开后的这一个实例。
    case_no = db.Column(db.Integer, nullable=False)
    repeat_no = db.Column(db.Integer, nullable=False, default=1)
    case_run_id = db.Column(db.String(16), nullable=False, unique=True)
    dataset_row_no = db.Column(db.Integer)
    browser = db.Column(db.String(16), nullable=False, default="chromium")
    viewport = db.Column(db.String(16), nullable=False, default="1440x900")
    snapshot = db.Column(db.JSON, nullable=False)


# 结果查看 · 用例级结果
# task_case_id 关联具体执行实例。同一用例在多个视口下运行时，报告据此区分各次结果。
# 汇总某次用例执行的状态与时间。即使某一步失败，平台仍要记录其余步骤的去向。
class CaseResult(Base):
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)

    # unique 保证一个 TaskCase 最多对应一条用例结果。
    # 下面的 StepResult 则允许一个用例结果关联多行步骤。
    task_case_id = db.Column(db.Integer, db.ForeignKey("task_case.id"), nullable=False, unique=True)
    case_name = db.Column(db.String(120), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="PENDING", index=True)
    dataset_row_no = db.Column(db.Integer)
    repeat_no = db.Column(db.Integer)
    browser = db.Column(db.String(16), nullable=False, default="chromium")
    viewport = db.Column(db.String(16), nullable=False, default="1440x900")
    started_at = db.Column(DATETIME(fsp=6))
    finished_at = db.Column(DATETIME(fsp=6))
    duration_ms = db.Column(db.Integer)
    error_code = db.Column(db.String(60))
    message = db.Column(db.Text)
    skip_reason = db.Column(db.String(190))
    failure_category = db.Column(db.String(24))


# 结果查看 · 步骤级结果
# 查看测试结果与报告时按用例实例读取步骤。snapshot 保留当时的输入，evidence、错误信息和截图记录执行结果。
class StepResult(Base):
    __table_args__ = (UniqueConstraint("case_result_id", "step_no", name="uq_result_step_order"),)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)

    # 找一次具体的失败动作时，先用 case_result_id 确定用例执行实例，
    # 再看 step_no 定位到其中哪一步。
    case_result_id = db.Column(db.Integer, db.ForeignKey("case_result.id"), nullable=False, index=True)
    step_no = db.Column(db.Integer, nullable=False)
    keyword_code = db.Column(db.String(24), nullable=False)
    session = db.Column(db.String(16), nullable=False, default="default", server_default="default")
    # 板块名，跟快照一起冻结：报告按它聚合，历史结果不会因为后来改了板块名而变
    section = db.Column(db.String(60))

    # snapshot 描述本来要做什么，evidence 描述实际看到了什么。
    # 对照这两列可以解释断言失败。
    snapshot = db.Column(db.JSON, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="PENDING", index=True)
    started_at = db.Column(DATETIME(fsp=6))
    finished_at = db.Column(DATETIME(fsp=6))
    duration_ms = db.Column(db.Integer)
    error_code = db.Column(db.String(60))
    message = db.Column(db.Text)
    current_url = db.Column(db.String(2048))
    evidence = db.Column(db.JSON, nullable=False, default=dict)

    # 多条候选定位可能指向同一个控件，记录实际命中的层级和定位值有助于以后维护元素库。
    locator_level = db.Column(db.Integer)
    resolved_locator = db.Column(db.String(512))
    # 截图可能因页面已关闭或遮罩失败而缺失，需结合状态与原因判断，不能只看文件编号。
    screenshot_status = db.Column(db.String(20), nullable=False, default="NOT_REQUIRED")
    screenshot_reason = db.Column(db.Text)

    # artifact_id 指向截图产物。未截图或截图失败时需要结合截图状态判断，
    # 不能通过空编号推断业务失败。
    artifact_id = db.Column(db.Integer, db.ForeignKey("artifact.id", use_alter=True, name="fk_step_artifact"))


# 结果查看 · 截图与文件归属
# 产物表保存文件的相对路径和归属。下载时按所属任务鉴权，客户端只需提供产物编号。
class Artifact(Base):
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    step_result_id = db.Column(db.Integer, db.ForeignKey("step_result.id"))
    relative_path = db.Column(db.String(500), nullable=False)
    media_type = db.Column(db.String(80), nullable=False, default="image/png")
    size_bytes = db.Column(db.Integer, nullable=False)
# endregion


# region 质量发现、缺陷与回归计划
# 质量问题与步骤成败分开记录。例如搜索断言通过时，页面仍可能有布局问题。
class Finding(Base):
    """一条质量事实。执行结论在 CaseResult，质量结论在这里，两者互不覆盖。

    每次运行一行（task_id + fingerprint 唯一）：同一处问题在多次运行里是不同行，
    状态（NEW/EXISTING/FIXED）在写入时按项目历史判定，趋势因此可以直接按运行聚合。
    """

    __table_args__ = (
        UniqueConstraint("task_id", "fingerprint", name="uq_finding_task_fingerprint"),
        Index("ix_finding_project_fingerprint", "project_id", "fingerprint"),
        Index("ix_finding_project_last_seen", "project_id", "last_seen_at"),
        Index("ix_finding_task_dimension", "task_id", "dimension", "severity"),
    )
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"))
    case_result_id = db.Column(db.Integer, db.ForeignKey("case_result.id"))
    step_result_id = db.Column(db.Integer, db.ForeignKey("step_result.id"))
    dimension = db.Column(db.String(16), nullable=False)
    rule_id = db.Column(db.String(96), nullable=False)
    severity = db.Column(db.String(8), nullable=False)
    target_key = db.Column(db.String(190), nullable=False)
    fingerprint = db.Column(db.String(32), nullable=False)
    status = db.Column(db.String(10), nullable=False, default="NEW", index=True)
    title = db.Column(db.String(200), nullable=False)
    detail = db.Column(db.JSON, nullable=False, default=dict)
    occurrences = db.Column(db.Integer, nullable=False, default=1)
    first_seen_at = db.Column(DATETIME(fsp=6), nullable=False, default=now)
    last_seen_at = db.Column(DATETIME(fsp=6), nullable=False, default=now)
    defect_id = db.Column(db.Integer)


# 供后续截图比较的参照图。基线与本次比较产生的差异记录分开。
class VisualBaseline(Base):
    """视觉基线：一个 (页面, 镜头, 视口, 浏览器) 一条版本链。

    跨浏览器共用基线是视觉回归最常见的死法——Firefox 与 Chromium 的字体度量不同，
    共用等于每次必红。所以浏览器是键的一部分，不是附属属性。
    """

    __table_args__ = (
        UniqueConstraint("project_id", "baseline_key", "version", name="uq_visual_baseline_version"),
        Index("ix_visual_baseline_lookup", "project_id", "baseline_key"),
    )
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    baseline_key = db.Column(db.String(190), nullable=False)
    shot_name = db.Column(db.String(64), nullable=False, default="page")
    page_key = db.Column(db.String(96))
    viewport = db.Column(db.String(16), nullable=False, default="1440x900")
    browser = db.Column(db.String(16), nullable=False, default="chromium")
    artifact_id = db.Column(db.Integer, db.ForeignKey("artifact.id"), nullable=False)
    checksum = db.Column(db.String(64), nullable=False)
    width = db.Column(db.Integer, nullable=False)
    height = db.Column(db.Integer, nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    approved_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    approved_at = db.Column(DATETIME(fsp=6))
    note = db.Column(db.String(255), nullable=False, default="")


class VisualDiff(Base):
    __table_args__ = (Index("ix_visual_diff_task", "task_id", "case_result_id"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    case_result_id = db.Column(db.Integer, db.ForeignKey("case_result.id"))
    step_result_id = db.Column(db.Integer, db.ForeignKey("step_result.id"))
    baseline_id = db.Column(db.Integer, db.ForeignKey("visual_baseline.id"))
    actual_artifact_id = db.Column(db.Integer, db.ForeignKey("artifact.id"), nullable=False)
    diff_artifact_id = db.Column(db.Integer, db.ForeignKey("artifact.id"))
    pixel_total = db.Column(db.Integer, nullable=False, default=0)
    pixel_diff = db.Column(db.Integer, nullable=False, default=0)
    diff_ratio = db.Column(db.Float, nullable=False, default=0.0)
    max_region_px = db.Column(db.Integer, nullable=False, default=0)
    regions = db.Column(db.JSON, nullable=False, default=list)
    threshold = db.Column(db.Float, nullable=False, default=0.001)
    passed = db.Column(db.Boolean, nullable=False, default=False)
    reason = db.Column(db.String(32), nullable=False, default="PASS")


class PerfSample(Base):
    """一次页面加载的前端性能采样。

    绝对值在 Vite dev server 下没有参考意义（含 HMR 与未压缩模块），
    所以这里存的是"事实"，判定交给"与上一次同类采样相比"的规则。
    """

    __table_args__ = (
        Index("ix_perf_lookup", "project_id", "page_key", "viewport", "browser"),
        Index("ix_perf_task", "task_id"),
    )
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False)
    case_result_id = db.Column(db.Integer, db.ForeignKey("case_result.id"))
    step_result_id = db.Column(db.Integer, db.ForeignKey("step_result.id"))
    page_key = db.Column(db.String(96), nullable=False)
    viewport = db.Column(db.String(16), nullable=False, default="1440x900")
    browser = db.Column(db.String(16), nullable=False, default="chromium")
    url_path = db.Column(db.String(500), nullable=False, default="/")
    ttfb_ms = db.Column(db.Float)
    dom_ms = db.Column(db.Float)
    load_ms = db.Column(db.Float)
    fp_ms = db.Column(db.Float)
    fcp_ms = db.Column(db.Float)
    lcp_ms = db.Column(db.Float)
    cls = db.Column(db.Float)
    tbt_ms = db.Column(db.Float)
    long_tasks = db.Column(db.Integer)
    request_count = db.Column(db.Integer)
    transfer_bytes = db.Column(db.Integer)


class Defect(Base):
    """缺陷工单：把一条 finding 变成需要人负责的东西。

    `fingerprint` 从来源 finding 复制而来——回归验证靠它自动匹配，
    所以缺陷不是"一段文字"，而是"一个带着指纹的断言"。
    """

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_defect_code"),
        Index("ix_defect_project_status", "project_id", "status"),
        Index("ix_defect_fingerprint", "project_id", "fingerprint"),
    )
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    code = db.Column(db.String(16), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    dimension = db.Column(db.String(16), nullable=False)
    severity = db.Column(db.String(8), nullable=False)
    status = db.Column(db.String(12), nullable=False, default="NEW", index=True)
    fingerprint = db.Column(db.String(32), nullable=False)
    source_finding_id = db.Column(db.Integer, db.ForeignKey("finding.id"))
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"))
    assignee_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    confirmed_at = db.Column(DATETIME(fsp=6))
    fixed_at = db.Column(DATETIME(fsp=6))
    verified_at = db.Column(DATETIME(fsp=6))
    closed_at = db.Column(DATETIME(fsp=6))
    verified_task_id = db.Column(db.Integer, db.ForeignKey("task.id"))


# 计划描述何时运行，实际每次触发由 RegressionRun 单独跟踪。
class RegressionSchedule(Base):
    """定时回归计划：每隔 N 秒排一次同样的任务。

    `next_run_at` 只往前走，不补课：Worker 停机期间错过的轮次，恢复后只补一次，
    然后把下一次推到 `now + interval`。补一串只会制造一串毫无意义的重复运行。
    """

    __table_args__ = (Index("ix_schedule_due", "enabled", "next_run_at"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    case_ids = db.Column(db.JSON, nullable=False, default=list)
    viewports = db.Column(db.JSON, nullable=False, default=list)
    repeat_count = db.Column(db.Integer, nullable=False, default=1)
    interval_seconds = db.Column(db.Integer, nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    next_run_at = db.Column(DATETIME(fsp=6), nullable=False)
    last_task_id = db.Column(db.Integer, db.ForeignKey("task.id"))
    last_fired_at = db.Column(DATETIME(fsp=6))
    skipped_count = db.Column(db.Integer, nullable=False, default=0)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)


class RegressionRun(Base):
    """一次触发的记录，同时充当**互斥锁**。

    `open_slot` 在跑着时等于计划 id，跑完置 NULL；`UNIQUE(open_slot)` 让"第二次排队"
    直接撞唯一约束。MySQL 的唯一索引允许多个 NULL，所以关闭后不占用槽位。
    """

    __table_args__ = (
        UniqueConstraint("open_slot", name="uq_regression_open_slot"),
        Index("ix_run_schedule", "schedule_id", "id"),
    )
    schedule_id = db.Column(db.Integer, db.ForeignKey("regression_schedule.id"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), index=True)
    status = db.Column(db.String(16), nullable=False, default="QUEUED")
    fired_at = db.Column(DATETIME(fsp=6), nullable=False)
    finished_at = db.Column(DATETIME(fsp=6))
    open_slot = db.Column(db.Integer)
    trigger = db.Column(db.String(16), nullable=False, default="SCHEDULED")
# endregion


# region 执行任务 · 运行日志、Worker 心跳与环境租约
# 按任务和步骤追溯运行事件。后台服务本身的事件也可以没有业务步骤。
class RunLog(Base):
    source = db.Column(db.String(20), nullable=False, default="WORKER", index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), index=True)
    case_result_id = db.Column(db.Integer, db.ForeignKey("case_result.id"))
    step_result_id = db.Column(db.Integer, db.ForeignKey("step_result.id"))
    request_id = db.Column(db.String(36))
    level = db.Column(db.String(10), nullable=False)
    event = db.Column(db.String(80), nullable=False)
    message = db.Column(db.Text, nullable=False)
    details = db.Column(db.JSON, nullable=False, default=dict)


# 进程级心跳与任务级心跳分别记录，异常回收时需核对对应的 Worker 身份。
class WorkerStatus(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.String(36), nullable=False)
    pid = db.Column(db.Integer, nullable=False)
    last_heartbeat = db.Column(DATETIME(fsp=6), nullable=False)


# 环境快照描述可恢复的业务库基线。任务快照描述要执行的步骤，两者用途不同。
class Snapshot(Base):
    __table_args__ = (UniqueConstraint("code", name="uq_snapshot_code"),)
    code = db.Column(db.String(64), nullable=False)
    schema_version = db.Column(db.String(64), nullable=False, default="")
    seed_version = db.Column(db.String(64), nullable=False, default="")
    dump_path = db.Column(db.String(500), nullable=False)
    checksum = db.Column(db.String(64), nullable=False)
    row_counts = db.Column(db.JSON, nullable=False, default=dict)
    auto_increment = db.Column(db.JSON, nullable=False, default=dict)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class Environment(Base):
    __table_args__ = (UniqueConstraint("code", name="uq_environment_code"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), index=True)
    code = db.Column(db.String(32), nullable=False)
    db_name = db.Column(db.String(64), nullable=False)
    redis_db = db.Column(db.Integer, nullable=False)
    backend_url = db.Column(db.String(255), nullable=False)
    frontend_url = db.Column(db.String(255), nullable=False)
    upload_dir = db.Column(db.String(255), nullable=False)
    snapshot_code = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="FREE", index=True)
    last_ready_at = db.Column(DATETIME(fsp=6))
    note = db.Column(db.String(255), nullable=False, default="")


# 一次租约记录从领取环境到恢复完成的全过程。任务进入终态时，租约可能仍未释放。
# 环境租约连接执行任务与环境，归还记录也是结果页判断数据恢复状态的依据。
class EnvironmentLease(Base):
    # 环境可以先后服务多次任务。每次租用都有自己的时间与恢复结果，
    # 这样查询旧任务不会误用当前环境状态。
    environment_id = db.Column(db.Integer, db.ForeignKey("environment.id"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), index=True)
    purpose = db.Column(db.String(32), nullable=False, default="TASK")
    snapshot_code = db.Column(db.String(64), nullable=False)

    # 从开始准备、准备完成到最终归还分别记时。恢复失败也可能有归还时间，
    # 要继续查看 result。
    started_at = db.Column(DATETIME(fsp=6), nullable=False, default=now)
    ready_at = db.Column(DATETIME(fsp=6))
    released_at = db.Column(DATETIME(fsp=6))
    restore_ms = db.Column(db.Integer)
    result = db.Column(db.String(16), nullable=False, default="PENDING")
    fingerprint = db.Column(db.String(64))
    detail = db.Column(db.JSON, nullable=False, default=dict)
# endregion


HIDDEN = {"password_hash", "ciphertext", "refresh_jti_hash", "request_hash", "idempotency_key"}


# region 权限检查与需求覆盖
class AuthzEndpoint(Base):
    """接口权限面：一行 = 一个 HTTP 接口。

    批量越权需要知道"有哪些接口可撞"，但平台不该去读某个仓库的源码路径——
    清单由扫描脚本导入一次，之后它就是项目资产，跟着项目走。
    """

    __table_args__ = (UniqueConstraint("project_id", "method", "path", name="uq_authz_endpoint"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    method = db.Column(db.String(8), nullable=False)
    path = db.Column(db.String(300), nullable=False)
    perm = db.Column(db.String(120), nullable=False, default="")
    # 写接口才参与纵向越权：读接口低权角色本来就该看得见，撞了也不算越权
    mutating = db.Column(db.Boolean, nullable=False, default=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(DATETIME(fsp=6), nullable=False, default=now, onupdate=now)


class Requirement(Base):
    """需求条目：验收矩阵的一行。

    平台原来的"覆盖"只数页面和元素——那回答的是"资产配够没有"，不是"业务验没验"。
    需求是被测系统的语言（A-LOAN-05 借用到期催还），用例是平台的语言，两者用
    case_requirement 连起来，矩阵才追得回"这条需求靠哪条用例证明、证据在哪个任务"。
    """

    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_requirement_project_code"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    code = db.Column(db.String(40), nullable=False)
    domain = db.Column(db.String(60), nullable=False, default="")
    title = db.Column(db.String(200), nullable=False)
    # 需求由哪类角色完成：同一格里要能看出"这是学生能做的还是资产员能做的"
    role = db.Column(db.String(60), nullable=False, default="")
    precondition = db.Column(db.Text, nullable=False, default="")
    action = db.Column(db.Text, nullable=False, default="")
    expect_ui = db.Column(db.Text, nullable=False, default="")
    expect_code = db.Column(db.Text, nullable=False, default="")
    expect_db = db.Column(db.Text, nullable=False, default="")
    priority = db.Column(db.String(4), nullable=False, default="P1")
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(DATETIME(fsp=6), nullable=False, default=now, onupdate=now)


# 用关联记录表示用例与需求的多对多关系，同一条用例可以覆盖多个需求。
class CaseRequirement(Base):
    """用例 ↔ 需求：多对多。一条链路可以同时证明"能申请"和"能归还"。"""

    __table_args__ = (UniqueConstraint("case_id", "requirement_id", name="uq_case_requirement"),)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"), nullable=False, index=True)
    requirement_id = db.Column(db.Integer, db.ForeignKey("requirement.id"), nullable=False, index=True)
# endregion


# 将模型转成可以交给调用方的数据，注意各类记录需要排除的内部字段。
def public(row):
    if row is None:
        return None
    result = {}
    for col in row.__table__.columns:
        if col.name in HIDDEN:
            continue
        val = getattr(row, col.name)
        result[col.name] = (
            val.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
            if isinstance(val, datetime)
            else val
        )
    if isinstance(row, SecretConfig):
        result["configured"] = bool(row.ciphertext)
    if isinstance(row, Element):
        result["locators"] = [
            {"priority": item.priority, "kind": item.kind, "value": item.value}
            for item in db.session.scalars(
                db.select(ElementLocator)
                .where(ElementLocator.element_id == row.id)
                .order_by(ElementLocator.priority)
            ).all()
        ]
    return result
