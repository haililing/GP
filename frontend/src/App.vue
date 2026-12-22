<script setup lang="ts">
// App.vue　应用外壳。
// 菜单按平台角色显示。路由守卫负责页面跳转，接口权限仍由后端检查。

import { useSession } from "./session";
import { router } from "./router";
import { ElMessage } from "element-plus";
import { errorMessage } from "./api";
const session = useSession();
// 退出时既要结束平台会话，也要让当前页面回到登录入口。
async function logout() {
  try {
    await session.logout();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    await router.replace("/login");
  }
}
</script>
<template>
  <div v-if="session.user" class="shell">
    <aside class="sidebar">
      <RouterLink :to="session.user.role === 'admin' ? '/monitor' : '/'" class="brand"
        ><span class="brand-mark">序</span
        ><span>序测<small>WEB AUTOTEST</small></span></RouterLink
      >
      <template v-if="session.user.role === 'admin'">
        <div class="nav-label">平台管理</div>
        <RouterLink to="/monitor" class="nav-item"
          >◷ <span>全局任务监控</span></RouterLink
        >
        <RouterLink to="/projects" class="nav-item">◫ <span>项目查阅</span></RouterLink>
        <RouterLink to="/users" class="nav-item"
          >♙ <span>用户管理</span></RouterLink
        >
        <RouterLink to="/system-logs" class="nav-item"
          >≡ <span>系统日志</span></RouterLink
        >
        <RouterLink to="/settings" class="nav-item"
          >⚙ <span>执行与关键字</span></RouterLink
        >
      </template>
      <template v-else>
        <div class="nav-label">工作空间</div>
        <RouterLink to="/" class="nav-item">◫ <span>测试工作台</span></RouterLink>
        <RouterLink to="/help" class="nav-item">? <span>关键字帮助</span></RouterLink>
      </template>
      <div class="sidebar-foot">
        <span class="online-dot"></span> 本机 · 单 Worker<small
          >Playwright</small
        >
      </div>
    </aside>
    <div class="main-shell">
      <header class="topbar">
        <span>配置有序，验证有据。</span>
        <div class="user">
          <span class="avatar">{{
            session.user.username.slice(0, 1).toUpperCase()
          }}</span
          ><span
            >{{ session.user.username }}
            <small>{{
              session.user.role === "admin" ? "管理员" : "测试人员"
            }}</small></span
          ><el-button text @click="logout">退出</el-button>
        </div>
      </header>
      <main><RouterView /></main>
    </div>
  </div>
  <RouterView v-else />
</template>
