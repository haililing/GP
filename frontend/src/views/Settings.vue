<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { all, api, errorMessage } from "../api";
const config = ref<any>(null),
  keywords = ref<any[]>([]);
onMounted(async () => {
  try {
    [config.value, keywords.value] = await Promise.all([
      api("get", "/settings/execution"),
      all("/keywords"),
    ]);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
});
async function save() {
  try {
    await api("put", "/settings/execution", config.value);
    ElMessage.success("执行配置已保存，新提交任务生效");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
async function saveKeyword(row: any) {
  try {
    await api("patch", `/keywords/${row.code}`, {
      description: row.description,
      enabled: row.enabled,
    });
    ElMessage.success("关键字配置已保存");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
</script>
<template>
  <div class="page-heading">
    <div>
      <span class="eyebrow">EXECUTION SETTINGS</span>
      <h1>执行与关键字<span class="title-dot">.</span></h1>
      <p>平台默认策略在任务提交时冻结，历史任务保留原配置。</p>
    </div>
  </div>
  <section class="panel settings-layout">
    <div v-if="config" class="settings-block">
      <h2>Chromium 执行策略</h2>
      <el-form label-position="top"
        ><el-form-item label="浏览器模式"
          ><el-radio-group v-model="config.headless"
            ><el-radio :value="true">无头</el-radio
            ><el-radio :value="false">有头</el-radio></el-radio-group
          ></el-form-item
        ><el-form-item label="默认步骤超时（毫秒）"
          ><el-input-number
            v-model="config.step_timeout_ms"
            :min="100"
            :max="120000" /></el-form-item
        ><el-form-item label="浏览器启动超时（毫秒）"
          ><el-input-number
            v-model="config.browser_start_timeout_ms"
            :min="1000"
            :max="120000" /></el-form-item
        ><el-form-item label="任务总超时（毫秒）"
          ><el-input-number
            v-model="config.task_timeout_ms"
            :min="1000"
            :max="3600000" /></el-form-item
        ><el-form-item label="截图独立预算（毫秒）"
          ><el-input-number
            v-model="config.screenshot_timeout_ms"
            :min="100"
            :max="10000" /></el-form-item
        ><el-form-item label="截图策略"
          ><el-radio-group v-model="config.screenshot_policy"
            ><el-radio value="failure">失败时尝试截图</el-radio
            ><el-radio value="all">每步额外截图</el-radio></el-radio-group
          ></el-form-item
        ><el-button type="primary" @click="save"
          >保存执行配置</el-button
        ></el-form
      >
    </div>
    <div>
      <h2>内置关键字</h2>
      <p class="muted">
        名称和执行规则由代码维护。停用后不能用于新提交的步骤。
      </p>
      <article v-for="row in keywords" :key="row.code" class="keyword-card">
        <div class="section-toolbar">
          <strong
            >{{ row.code }}
            <small class="muted">v{{ row.version }}</small></strong
          ><el-switch v-model="row.enabled" active-text="启用" />
        </div>
        <el-input
          v-model="row.description"
          type="textarea"
          :rows="2"
        /><el-button text type="primary" @click="saveKeyword(row)"
          >保存说明与状态</el-button
        >
      </article>
    </div>
  </section>
</template>
