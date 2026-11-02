<script setup lang="ts">
import { ref } from "vue";
import { ElMessage } from "element-plus";
import { useSession } from "../session";
import { router } from "../router";
import { errorMessage } from "../api";
const username = ref(""),
  password = ref(""),
  busy = ref(false);
const session = useSession();
async function login() {
  if (!username.value.trim() || !password.value)
    return ElMessage.warning("请输入账号和密码");
  busy.value = true;
  try {
    await session.login(username.value, password.value);
    password.value = "";
    const redirect = router.currentRoute.value.query.redirect;
    await router.push(
      typeof redirect === "string" && redirect.startsWith("/?")
        ? redirect
        : "/",
    );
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
      <small>本地自动化测试工作空间 · MVP-2</small>
    </div>
    <div class="login-panel">
      <div class="login-card">
        <span class="eyebrow">欢迎回来</span>
        <h2>登录工作空间</h2>
        <p class="muted">使用本机初始化的平台账号</p>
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
