<script setup lang="ts">
// TaskDetail.vue　独立任务详情页。
// 读取路由里的任务编号，决定返回位置，具体统计和证据由 ResultsPanel 展示。

import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { api } from "../api";
import ResultsPanel from "../components/ResultsPanel.vue";
import { positiveId } from "../navigation";
import { useSession } from "../session";

const route = useRoute();
const session = useSession();
// 结果查看 · 解析详情页的任务编号
// 地址栏中的编号先做格式检查，避免无效值触发错误查询。
const taskId = computed(() => positiveId(route.params.taskId));
const taskProjectId = ref<number>();
const project = ref<{ name: string; role: string }>();
const isAdmin = computed(() => session.user?.role === "admin");
const isTester = computed(() => session.user?.role === "tester");
const canExecute = computed(() =>
  isTester.value && ["owner", "editor"].includes(project.value?.role ?? ""),
);
const backToMonitor = computed(() => isAdmin.value && route.query.from !== "workspace");
const returnTo = computed(() => {
  if (backToMonitor.value) return { path: "/monitor" };
  const id = taskProjectId.value ?? positiveId(route.query.project);
  return {
    path: isAdmin.value ? "/projects" : "/",
    query: id ? { project: id, tab: "tasks" } : undefined,
  };
});

watch(taskId, () => { taskProjectId.value = undefined; });
watch(taskProjectId, async (id, _, onCleanup) => {
  let stale = false;
  onCleanup(() => { stale = true; });
  project.value = undefined;
  if (!id) return;
  try {
    // 项目资料是辅助信息。用户切换任务后，较早返回的请求不能覆盖新任务的项目名称。
    const result = await api("get", `/projects/${id}`);
    if (!stale) project.value = result;
  } catch {
    // A readable report still works if project metadata is unavailable.
  }
});
</script>

<template>
  <div class="page-heading task-detail-heading">
    <div>
      <h1 v-if="taskId">任务 #{{ taskId }}</h1>
      <h1 v-else>任务详情</h1>
      <p v-if="project">{{ project.name }}</p>
    </div>
    <RouterLink :to="returnTo" class="el-button">
      {{ backToMonitor ? "返回任务监控" : "返回项目任务" }}
    </RouterLink>
  </div>

  <section v-if="taskId" class="panel" aria-label="任务结果">
    <ResultsPanel
      :key="taskId"
      :task-id="taskId"
      :can-execute="canExecute"
      :actor-id="isTester ? session.user?.id : undefined"
      :can-cancel-any="isAdmin"
      @project="taskProjectId = $event"
    />
  </section>
  <el-alert v-else type="error" title="任务编号无效" :closable="false" show-icon />
</template>

<style scoped>
.task-detail-heading {
  flex-wrap: wrap;
  gap: 14px;
}
</style>
