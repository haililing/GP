// router.ts　页面路由表。
// 路径决定加载哪个 Vue 页面，访问前还要根据当前登录状态和平台角色判断去向。

import { createRouter, createWebHistory } from "vue-router";
import { useSession } from "./session";
import { legacyTaskLocation } from "./navigation";
const Login = () => import("./views/Login.vue");
const Workspace = () => import("./views/Workspace.vue");
const Settings = () => import("./views/Settings.vue");

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/login", component: Login },
    { path: "/", alias: "/projects", component: Workspace },
    {
      path: "/tasks/:taskId(\\d+)",
      name: "task-detail",
      component: () => import("./views/TaskDetail.vue"),
    },
    { path: "/settings", component: Settings, meta: { admin: true } },
    {
      path: "/users",
      component: () => import("./views/Users.vue"),
      meta: { admin: true },
    },
    {
      path: "/monitor",
      component: () => import("./views/Monitor.vue"),
      meta: { admin: true },
    },
    {
      path: "/system-logs",
      component: () => import("./views/SystemLogs.vue"),
      meta: { admin: true },
    },
    { path: "/help", component: () => import("./views/Help.vue") },
    { path: "/:pathMatch(.*)*", redirect: "/" },
  ],
});
// 路由守卫先恢复会话再检查管理权限，避免刷新页面时把尚未加载的用户当成访客。
router.beforeEach(async (to) => {
  const session = useSession();
  await session.initialize();
  if (to.path !== "/login" && !session.user)
    return { path: "/login", query: { redirect: to.fullPath } };
  if (to.meta.admin && session.user?.role !== "admin") return "/";
  const task = legacyTaskLocation(to.path, to.query);
  if (task) return task;
  if (to.path === "/login" && session.user)
    return session.user.role === "admin" ? "/monitor" : "/";
  if (to.fullPath === "/" && session.user?.role === "admin") return "/monitor";
});
