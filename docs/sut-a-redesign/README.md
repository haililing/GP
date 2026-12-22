# A 系统业务改造（已完成）

状态：P0–P13 完成；2026-12-10 真人式验收通过，验收范围与证据见
[acceptance-coverage.md](acceptance-coverage.md)。

改造范围：把 A「高校实验室设备资产与维修管理平台」从购置申请补齐到退出——
申请 → 审批/经费 → 采购/验收 → 建账/保管 → 预约/借还 → 维修/保养/校准 → 调拨/盘点/处置/安全整改 → 档案/报表/工作台。
权限按「真实角色 + 组织范围 + 当前指派 + 单据状态 + 职责分离」在后端统一判定，admin 无业务通权。

| 文档 | 内容 |
|---|---|
| [business-spec.md](business-spec.md) | 业务与权限规格：角色、审批节点、范围、职责分离、状态机 |
| [implementation-plan.md](implementation-plan.md) | 分阶段实施计划；§13 是唯一的阶段进度表 |
| [acceptance-coverage.md](acceptance-coverage.md) | 逐行验收覆盖：56 个功能行、D1–D17、证据路径、残余范围限制 |

代码位置：后端 `D:\RuoYi-Vue\ruoyi-asset`，前端 `D:\RuoYi-Vue3\src\views\asset` 与 `maintenance`；
迁移在 `D:\RuoYi-Vue\sql\domain`。验收命令与现场口径见仓库根目录 [HANDOVER.md](../../HANDOVER.md)。
