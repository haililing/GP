// navigation.ts　导航规则。
// 统一处理角色首页、旧链接中的任务编号以及登录后的返回地址。

const destinations = new Set([
  "/",
  "/projects",
  "/users",
  "/monitor",
  "/system-logs",
  "/help",
  "/settings",
]);

const adminOnly = new Set(["/users", "/monitor", "/system-logs", "/settings"]);
const legacyTaskPaths = new Set(["/", "/projects", "/monitor"]);

// 路由参数来自地址栏，要先确认是有效编号才能用于查询。
export function positiveId(value: unknown): number | undefined {
  if (typeof value !== "string" || !/^\d+$/.test(value)) return;
  const id = Number(value);
  return Number.isSafeInteger(id) && id > 0 ? id : undefined;
}

export function legacyTaskLocation(path: string, query: Record<string, unknown>) {
  const taskId = positiveId(query.task);
  if (!legacyTaskPaths.has(path) || taskId === undefined) return;

  return {
    name: "task-detail",
    params: { taskId },
    query: {
      from: path === "/monitor" ? "monitor" : "workspace",
      project: positiveId(query.project) ? String(query.project) : undefined,
      case: positiveId(query.case) ? String(query.case) : undefined,
      step: positiveId(query.step) ? String(query.step) : undefined,
      advanced: query.advanced === "1" || query.advanced === "0" ? query.advanced : undefined,
    },
    replace: true,
  };
}

// 登录后返回页面前先检查目标地址，避免跟随不适合当前用户的跳转。
export function safeRedirect(value: unknown, role?: string) {
  const home = role === "admin" ? "/monitor" : "/";
  if (
    typeof value !== "string" ||
    !value.startsWith("/") ||
    value.startsWith("//") ||
    value.includes("\\")
  )
    return home;
  try {
    const url = new URL(value, "http://local.invalid");
    const taskMatch = /^\/tasks\/(\d+)$/.exec(url.pathname);
    if (url.origin !== "http://local.invalid" ||
        (!destinations.has(url.pathname) && !positiveId(taskMatch?.[1])))
      return home;
    if (role === "tester" && adminOnly.has(url.pathname)) return home;
    const destination = url.pathname + url.search + url.hash;
    return destination === "/" ? home : destination;
  } catch {
    return home;
  }
}
