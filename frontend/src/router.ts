import { createRouter, createWebHistory } from "vue-router";
import { useSession } from "./session";
const Login = () => import("./views/Login.vue");
const Workspace = () => import("./views/Workspace.vue");
const Settings = () => import("./views/Settings.vue");

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/login", component: Login },
    { path: "/", component: Workspace },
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
router.beforeEach(async (to) => {
  const session = useSession();
  await session.initialize();
  if (to.path !== "/login" && !session.user)
    return { path: "/login", query: { redirect: to.fullPath } };
  if (to.meta.admin && session.user?.role !== "admin") return "/";
  if (to.path === "/login" && session.user) return "/";
});
