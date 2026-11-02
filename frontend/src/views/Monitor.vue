<script setup lang="ts">
import TaskHistory from "../components/TaskHistory.vue";
</script>
<template>
  <div class="page-heading">
    <div>
      <span class="eyebrow">GLOBAL EXECUTION</span>
      <h1>全局任务监控<span class="title-dot">.</span></h1>
      <p>跨项目查看进度、异常与历史报告，并管理取消请求。</p>
    </div>
  </div>
  <section class="panel"><TaskHistory /></section>
</template>
