import { ElMessage, ElMessageBox } from "element-plus";
import { api, errorMessage } from "./api";

const titles: Record<string, string> = {
  project: "项目",
  case: "用例",
  page: "页面",
  element: "元素",
  state: "状态",
  dataset: "数据集",
  template: "准备模板",
  environment: "默认环境配置",
};
const actions: Record<string, string> = {
  archive: "归档",
  restore: "恢复",
  enable: "启用",
  purge: "永久删除",
};

// DELETE 只调用独立的永久删除接口。旧版停用接口保持原样。
export async function manageResource(
  pid: number,
  kind: string,
  row: any,
  action: string,
) {
  const path = `/projects/${pid}/lifecycle/${kind}/${row.id}`;
  const name = titles[kind];
  const verb = actions[action];
  try {
    if (action === "purge") {
      const review = await api("get", path);
      if (review.blockers.length) {
        const refs = review.blockers.map(
          (ref: { label: string; count: number; ids: number[] }) =>
            `${ref.label} × ${ref.count}（#${ref.ids.join("、#")}${ref.count > ref.ids.length ? " 等" : ""}）`,
        );
        await ElMessageBox.alert(
          [
            `「${review.name}」仍有关联，已阻止删除。`,
            ...refs,
            "请先处理相关引用。需要保留历史时可使用停用或归档。",
          ].join("\n"),
          "无法永久删除" + name,
          {
            type: "warning",
            customClass: "reference-list",
            confirmButtonText: "知道了",
          },
        );
        return false;
      }
      const included = review.included ? `将同时删除 ${review.included}。` : "";
      const scope =
        kind === "environment"
          ? "只清除项目访问配置，保留运行环境和被测系统数据。"
          : "";
      await ElMessageBox.confirm(
        `确定永久删除${name}「${review.name}」？${included}${scope}此操作无法撤销。`,
        "永久删除确认",
        {
          type: "warning",
          confirmButtonText: "永久删除",
          cancelButtonText: "取消",
          confirmButtonClass: "el-button--danger",
          autofocus: false,
        },
      );
      await api("delete", path, { confirmation: review.confirmation });
    } else {
      const note =
        action === "archive"
          ? "归档会停用并从日常列表收起，保留历史记录。"
          : action === "restore"
            ? "恢复后仍为停用状态，确认配置后可再次启用。"
            : "启用后可再次用于测试。";
      await ElMessageBox.confirm(
        `确定${verb}${name}「${row.name}」？${note}`,
        verb + name,
        { confirmButtonText: verb, cancelButtonText: "取消" },
      );
      await api("patch", path, { action });
    }
    ElMessage.success(name + "已" + verb);
    return true;
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(errorMessage(e));
    return false;
  }
}
