<script setup lang="ts">
// Login.vue　平台登录页。
// 收集平台账号并交给会话仓库处理，成功后依据用户角色选择落地页面。

import { ref } from "vue";
import { ElMessage } from "element-plus";
import { useSession } from "../session";
import { router } from "../router";
import { errorMessage } from "../api";
import { safeRedirect } from "../navigation";

// ref 让表单输入与变量保持同步。在脚本里通过 .value 读取，
// 在 Vue 模板里可直接绑定变量名。
const username = ref(""),
  password = ref(""),
  busy = ref(false);
const session = useSession();
// 表单提交后等待登录结果，避免身份尚未写入就进入受保护的页面。
async function login() {
  if (!username.value.trim() || !password.value) return ElMessage.warning("请输入账号和密码");

  // busy 在请求期间控制按钮的加载状态。无论成功或失败，finally 都要解除它，
  // 允许用户继续操作。
  busy.value = true;
  try {
    // 登录成功并保存会话后再跳转，保证目标路由能读取当前用户。
    await session.login(username.value, password.value);
    password.value = "";

    // redirect 可能来自用户访问受限页面时保留的地址。
    // 跳转前还要确认这个角色能够访问目标页面。
    const redirect = router.currentRoute.value.query.redirect;
    await router.push(safeRedirect(redirect, session.user?.role));
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <div class="login-page">
    <div class="login-story">
      <div class="brand">
        <span class="brand-mark">序</span
        ><span>序测<small>WEB AUTOTEST</small></span>
      </div>
      <div>
        <span class="eyebrow">从步骤到证据</span>
        <h1>让每一次验证，<br />都有清晰的依据。</h1>
        <p>
          维护页面与元素，编排关键字步骤。<br />让真实浏览器执行，让结果留下证据。
        </p>
        <div class="flow-preview">
          <span>配置</span><i>→</i><span>执行</span><i>→</i><span>证据</span>
        </div>
      </div>
      <small>本地自动化测试工作空间 · 阶段 F</small>
    </div>
    <div class="login-panel">
      <div class="login-card">
        <span class="eyebrow">欢迎回来</span>
        <h2>登录工作空间</h2>
        <p class="muted">使用本机初始化的平台账号</p>
        <!-- 登录表单提交时调用上面的 login()，账号密码只交给平台的登录接口核验。 -->
        <el-form label-position="top" @submit.prevent="login"
          ><el-form-item label="账号"
            ><el-input
              v-model="username"
              autocomplete="username"
              placeholder="请输入平台账号"
              size="large" /></el-form-item
          ><el-form-item label="密码"
            ><el-input
              v-model="password"
              type="password"
              autocomplete="current-password"
              placeholder="请输入平台密码"
              show-password
              size="large" /></el-form-item
          ><el-button
            type="primary"
            native-type="submit"
            size="large"
            :loading="busy"
            class="full"
            >登录</el-button
          ></el-form
        >
        <p class="login-note">平台账号与被测系统账号分别管理。</p>
      </div>
    </div>
  </div>
</template>
