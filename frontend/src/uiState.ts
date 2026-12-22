// uiState.ts　界面显示偏好。
// 高级视图决定是否展示额外的质量治理入口，不会赋予用户新的服务端权限。

import { ref, watch } from "vue";

// 这三项保留实现，等项目需要时再恢复入口。
export const showSecondaryProjectTools = false;

/**
 * 高级视图开关（质量看板 / 缺陷 / 视觉基线）。
 *
 * 为什么抽成模块而不是各组件自己读 route：
 * 开关在项目头部切换，结果面板在另一个组件里（还可能是任务历史那个入口打开的），
 * 两边各读一次 route.query 就会出现"导航里已经隐藏、结果面板还露出缺陷入口"的错位。
 * 这里只保留一份状态：URL 决定初值，会话内切换全局生效。
 */
const STORAGE_KEY = "gp.advanced";

function initial(): boolean {
  if (typeof window === "undefined") return false;
  const flag = new URLSearchParams(window.location.search).get("advanced");
  if (flag === "1") return true;
  if (flag === "0") return false;
  try {
    return window.sessionStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export const advancedMode = ref(initial());

// 监听显示偏好变化，使刷新页面后仍可沿用用户的选择。
watch(advancedMode, (value) => {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, value ? "1" : "0");
  } catch {
    /* 隐私模式下写不进去就算了，不影响当次会话 */
  }
});

export function toggleAdvancedMode(): void {
  advancedMode.value = !advancedMode.value;
}
