<script setup lang="ts">
// TaskHistory.vue　任务列表。
// 管理员监控和项目执行页复用此组件，查询范围由页面传入的项目和筛选条件决定。

import { onMounted, onUnmounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, all, errorMessage } from "../api";
import { useSession } from "../session";
import { canCancelTask, requestTaskCancellation } from "../taskActions";
const props = withDefaults(
  defineProps<{
    projectId?: number;
    canExecute?: boolean;
    source?: "monitor" | "workspace";
    preset?: "active" | "attention" | "all";
  }>(),
  { source: "workspace", preset: "all" },
);
const router = useRouter(),
  session = useSession();
const rows = ref<any[]>([]),
  projects = ref<any[]>([]),
  cases = ref<any[]>([]),
  total = ref(0),
  page = ref(1);
const project = ref<number | undefined>(props.projectId),
  dates = ref<string[]>([]),
  busy = ref(false);
// 提交人、生命周期和用例结果分别筛选，完成的任务也可能含失败用例。
const filters = ref<Record<string, string>>({
  task_id: "",
  case_id: "",
  status: "",
  result_status: "",
  exceptional: "",
  mine: "",
});
let timer: ReturnType<typeof setTimeout> | undefined;
let generation = 0,
  disposed = false;

// 执行任务 · 筛选任务与定时刷新
// 请求当前筛选范围的一页任务，进度来自已经写入的运行记录。
// 任务历史默认按可见项目查询，mine 额外限定创建者。任务运行或取消期间需要持续刷新进度。
async function load() {
  if (disposed) return;
  if (timer) clearTimeout(timer);
  const current = ++generation;
  busy.value = true;
  try {
    // URLSearchParams 将项目、提交人和状态编码到查询地址中。
    // 未选择的条件留空，避免把空字符串当成筛选值。
    const params = new URLSearchParams({ page: String(page.value) });
    if (project.value) params.set("project_id", String(project.value));
    Object.entries(filters.value).forEach(([k, v]) => {
      if (v) params.set(k, v);
    });

    // 任务监控用 active 查询等待中和运行中的任务，用 exceptional 筛选异常记录。全部历史可另按状态或时间过滤。
    if (props.preset === "active") {
      params.delete("status");
      params.set("active", "true");
    }
    if (props.preset === "attention") params.set("exceptional", "true");
    if (dates.value?.length === 2) {
      params.set("created_from", new Date(dates.value[0]!).toISOString());
      params.set("created_to", new Date(dates.value[1]!).toISOString());
    }
    const data = await api("get", `/tasks?${params}`);

    // 两轮加载可能先后颠倒。只有当前轮次能替换列表，避免新筛选条件下出现上一次的结果。
    if (current !== generation || disposed) return;
    rows.value = data.items;
    total.value = data.total;
  } catch (e) {
    if (!disposed) ElMessage.error(errorMessage(e));
  } finally {
    if (current === generation && !disposed) {
      busy.value = false;

      // 一次加载收尾后才预约下一次刷新，避免固定频率的定时器在慢请求期间继续堆积。
      timer = setTimeout(load, 3000);
    }
  }
}

// 换项目时先清除原项目的用例筛选，旧用例编号在新项目下没有意义。
watch(project, async (value, _, onCleanup) => {
  let stale = false;
  onCleanup(() => {
    stale = true;
  });
  filters.value.case_id = "";
  cases.value = [];
  page.value = 1;
  try {
    const loaded = value ? await all(`/test-cases?project_id=${value}`) : [];
    if (!stale) cases.value = loaded;
  } catch (e) {
    if (!stale) ElMessage.error(errorMessage(e));
  }
  if (!stale) await load();
});
watch(
  () => props.projectId,
  (value) => {
    project.value = value;
  },
);
watch(
  () => props.preset,
  () => {
    filters.value.status = "";
    filters.value.exceptional = "";
    page.value = 1;
    load();
  },
);
onMounted(async () => {
  try {
    if (!props.projectId) projects.value = await all("/projects");
    if (project.value) cases.value = await all(`/test-cases?project_id=${project.value}`);
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
});
onUnmounted(() => {
  // 离开页面后标记列表已销毁。即使最后一次网络请求刚好返回，也不应该继续刷新。
  disposed = true;
  generation++;
  if (timer) clearTimeout(timer);
});
// 结果查看 · 从历史记录进入详情
// 用任务编号定位本次运行，避免同一用例多次执行时打开其他批次的结果。
function show(row: { id: number; project_id?: number }) {
  const projectId = row.project_id ?? project.value;
  return router.push({
    name: "task-detail",
    params: { taskId: row.id },
    query: {
      from: props.source,
      project:
        projectId && Number.isSafeInteger(projectId) && projectId > 0 ? projectId : undefined,
    },
  });
}
// 执行任务 · 取消任务并刷新状态
// 取消有可能与任务自然结束同时发生，刷新后以服务端状态为准。
async function cancel(row: any) {
  if (!canCancel(row) || row.progress.cancel_pending) return;
  if (await requestTaskCancellation(row.id)) await load();
}
function canCancel(row: any) {
  return (
    canCancelTask(row.status) &&
    (session.user?.role === "admin" || (props.canExecute && row.created_by === session.user?.id))
  );
}
const names: Record<string, string> = {
  CREATED: "待提交",
  QUEUED: "排队中",
  RUNNING: "执行中",
  COMPLETED: "已完成",
  FAILED: "任务失败",
  INTERRUPTED: "中断",
  CANCELLED: "已取消",
};
defineExpose({ load });
</script>
<template>
  <div class="filter-grid">
    <el-select
      v-if="session.user?.role === 'tester'"
      v-model="filters.mine"
      data-testid="task-submitter-filter"
      clearable
      placeholder="全部提交人"
      @change="page = 1; load()"
      ><el-option label="我提交的" value="true"
    /></el-select>
    <el-select
      v-if="!projectId"
      v-model="project"
      clearable
      placeholder="全部项目"
      ><el-option
        v-for="p in projects"
        :key="p.id"
        :value="p.id"
        :label="p.name"
    /></el-select>
    <el-input v-model="filters.task_id" placeholder="任务ID" clearable />
    <el-select
      v-model="filters.case_id"
      clearable
      filterable
      :placeholder="project ? '用例' : '先选项目筛用例'"
      ><el-option
        v-for="c in cases"
        :key="c.id"
        :value="String(c.id)"
        :label="c.name"
    /></el-select>
    <el-select
      v-if="preset !== 'active'"
      v-model="filters.status"
      clearable
      placeholder="生命周期"
      ><el-option
        v-for="(label, value) in names"
        :key="value"
        :value="value"
        :label="label"
    /></el-select>
    <el-select
      v-model="filters.result_status"
      clearable
      placeholder="用例结果状态"
      ><el-option
        v-for="s in [
          'PASS',
          'FAIL',
          'SKIPPED',
          'INTERRUPTED',
          'PENDING',
          'RUNNING',
        ]"
        :key="s"
        :value="s"
        :label="s"
    /></el-select>
    <el-select
      v-if="preset !== 'attention'"
      v-model="filters.exceptional"
      clearable
      placeholder="所有任务"
      ><el-option label="仅异常/失败/取消" value="true" /><el-option
        label="排除异常"
        value="false"
    /></el-select>
    <el-date-picker
      v-model="dates"
      type="datetimerange"
      start-placeholder="创建起始时间"
      end-placeholder="创建结束时间"
    />
    <el-button
      type="primary"
      @click="
        page = 1;
        load();
      "
      >查询任务</el-button
    >
  </div>
  <p class="muted">
    每3秒更新。完成数量包含已收尾的通过、失败、跳过与中断结果；“已完成”仅表示任务处理结束。
  </p>
  <el-table :data="rows" empty-text="没有匹配的任务" :aria-busy="busy">
    <el-table-column prop="id" label="任务" width="80" /><el-table-column
      v-if="!projectId"
      label="项目"
      width="100"
      ><template #default="{ row }"
        >#{{ row.project_id }}</template
      ></el-table-column
    >
    <el-table-column label="生命周期" min-width="120"
      ><template #default="{ row }"
        ><el-tag
          :type="
            row.progress.cancel_pending
              ? 'warning'
              : row.status === 'RUNNING'
                ? 'success'
                : 'info'
          "
          >{{
            row.progress.cancel_pending ? "取消中" : names[row.status]
          }}</el-tag
        ></template
      ></el-table-column
    >
    <el-table-column label="进度" min-width="200"
      ><template #default="{ row }"
        ><span
          >用例 {{ row.progress.cases_completed }} /
          {{ row.progress.cases_total }} · 步骤
          {{ row.progress.steps_completed }} /
          {{ row.progress.steps_total }}</span
        ><small class="muted progress-line" v-if="row.progress.current_case"
          >{{ row.progress.current_case.name
          }}<span v-if="row.progress.current_step">
            · 第{{ row.progress.current_step.step_no }}步
            {{ row.progress.current_step.keyword_code }}</span
          ></small
        ></template
      ></el-table-column
    >
    <el-table-column
      prop="run_id"
      label="运行标识"
      min-width="140"
    /><el-table-column label="创建时间" min-width="170"
      ><template #default="{ row }">{{
        new Date(row.created_at).toLocaleString()
      }}</template></el-table-column
    >
    <el-table-column
      label="操作"
      :width="session.user?.role === 'admin' || canExecute ? 190 : 110"
      ><template #default="{ row }"
        ><el-button text type="primary" @click="show(row)"
          >任务详情</el-button
        ><el-button
          v-if="canCancel(row)"
          text
          type="danger"
          :disabled="row.progress.cancel_pending"
          @click="cancel(row)"
          >{{ row.progress.cancel_pending ? "取消中" : "取消任务" }}</el-button
        ></template
      ></el-table-column
    >
  </el-table>
  <el-pagination
    v-model:current-page="page"
    :page-size="20"
    :total="total"
    layout="prev,pager,next,total"
    @current-change="load"
  />
</template>
