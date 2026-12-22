// taskActions.ts　任务操作公共规则。
// 列表和详情页用相同逻辑判断取消入口是否可用。

import { ElMessage, ElMessageBox } from "element-plus";
import { api, errorMessage } from "./api";

// 结合当前身份和任务状态判断能否显示取消按钮，后端还会再次核实权限。
export function canCancelTask(status: string) {
  return ["CREATED", "QUEUED", "RUNNING"].includes(status);
}

// 列表和详情共用取消请求。运行中的任务需等 Worker 确认停止，界面不能提前显示已取消。
export async function requestTaskCancellation(taskId: number) {
  try {
    const action = await ElMessageBox.prompt(
      `取消任务 #${taskId} 的原因。运行任务将在当前有界调用结束后停止后续动作；已发生的操作不会撤销。`,
      "取消任务",
      {
        inputPlaceholder: "填写原因（最多500字）",
        inputValidator: (value: string) =>
          (!!value?.trim() && value.length <= 500) || "请填写1–500字原因",
      },
    );
    await api("post", `/tasks/${taskId}/cancel`, { reason: action.value });
    ElMessage.success("取消请求已保存");
    return true;
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(errorMessage(e));
    return false;
  }
}
