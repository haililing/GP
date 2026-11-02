import { createRouter, createWebHistory } from "vue-router";
import { useSession } from "./session";
import Login from "./views/Login.vue";
import Workspace from "./views/Workspace.vue";
import Settings from "./views/Settings.vue";

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/login", component: Login },
    { path: "/", component: Workspace },
    { path: "/settings", component: Settings, meta: { admin: true } },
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
