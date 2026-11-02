<script setup lang="ts">
import { useSession } from "./session";
import { router } from "./router";
import { ElMessage } from "element-plus";
import { errorMessage } from "./api";
const session = useSession();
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
      <RouterLink to="/" class="brand"
        ><span class="brand-mark">序</span
        ><span>序测<small>WEB AUTOTEST</small></span></RouterLink
      >
      <div class="nav-label">工作空间</div>
      <RouterLink to="/" class="nav-item">◫ <span>测试工作台</span></RouterLink>
      <RouterLink to="/help" class="nav-item"
        >? <span>关键字帮助</span></RouterLink
      >
      <template v-if="session.user.role === 'admin'">
        <RouterLink to="/monitor" class="nav-item"
          >◷ <span>全局任务监控</span></RouterLink
        >
        <RouterLink to="/users" class="nav-item"
          >♙ <span>用户管理</span></RouterLink
        >
        <RouterLink to="/system-logs" class="nav-item"
          >≡ <span>系统日志</span></RouterLink
        >
      </template>
      <RouterLink
        v-if="session.user.role === 'admin'"
        to="/settings"
        class="nav-item"
        >⚙ <span>执行与关键字</span></RouterLink
      >
      <div class="sidebar-foot">
        <span class="online-dot"></span> 本机 · 串行执行<small
          >阶段 F / Chromium</small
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
