<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, all, errorMessage } from "../api";
import { useSession } from "../session";
import ResultsPanel from "./ResultsPanel.vue";
const props = defineProps<{ projectId?: number }>();
const route = useRoute(),
  router = useRouter(),
  session = useSession();
const rows = ref<any[]>([]),
  projects = ref<any[]>([]),
  cases = ref<any[]>([]),
  total = ref(0),
  page = ref(1);
const project = ref<number | undefined>(props.projectId),
  dates = ref<string[]>([]),
  busy = ref(false),
  reportId = ref(0),
  reportOpen = ref(false);
const filters = ref<Record<string, string>>({
  task_id: "",
  case_id: "",
  status: "",
  result_status: "",
  exceptional: "",
});
let timer: ReturnType<typeof setTimeout> | undefined;
let generation = 0,
  disposed = false;
async function load() {
  if (timer) clearTimeout(timer);
  const current = ++generation;
  busy.value = true;
  try {
    const params = new URLSearchParams({ page: String(page.value) });
    if (project.value) params.set("project_id", String(project.value));
    Object.entries(filters.value).forEach(([k, v]) => {
      if (v) params.set(k, v);
    });
    if (dates.value?.length === 2) {
      params.set("created_from", new Date(dates.value[0]!).toISOString());
      params.set("created_to", new Date(dates.value[1]!).toISOString());
    }
    const data = await api("get", `/tasks?${params}`);
    if (current !== generation || disposed) return;
    rows.value = data.items;
    total.value = data.total;
  } catch (e) {
    if (!disposed) ElMessage.error(errorMessage(e));
  } finally {
    if (current === generation && !disposed) {
      busy.value = false;
      timer = setTimeout(load, 3000);
    }
  }
}
watch(project, async (value) => {
  filters.value.case_id = "";
  page.value = 1;
  try {
    cases.value = value ? await all(`/test-cases?project_id=${value}`) : [];
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
  await load();
});
watch(
  () => props.projectId,
  (value) => {
    project.value = value;
  },
);
onMounted(async () => {
  try {
    if (!props.projectId) projects.value = await all("/projects");
    if (project.value)
      cases.value = await all(`/test-cases?project_id=${project.value}`);
    await load();
    const id = Number(route.query.task);
    if (!props.projectId && Number.isSafeInteger(id) && id > 0) show(id);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
});
onUnmounted(() => {
  disposed = true;
  generation++;
  if (timer) clearTimeout(timer);
});
function show(id: number) {
  reportId.value = id;
  reportOpen.value = true;
  router.replace({
    query: { ...route.query, task: id, case: undefined, step: undefined },
  });
}
watch(reportOpen, (open) => {
  if (!open)
    router.replace({
      query: {
        ...route.query,
        task: undefined,
        case: undefined,
        step: undefined,
      },
    });
});
async function cancel(row: any) {
  try {
    const result = await ElMessageBox.prompt(
      `取消任务 #${row.id} 的原因。运行任务将在当前有界调用结束后停止后续动作；已发生的操作不会撤销。`,
      "取消任务",
      {
        inputPlaceholder: "填写原因（最多500字）",
        inputValidator: (value: string) =>
          (!!value?.trim() && value.length <= 500) || "请填写1–500字原因",
      },
    );
    await api("post", `/tasks/${row.id}/cancel`, { reason: result.value });
    ElMessage.success("取消请求已保存");
    await load();
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(errorMessage(e));
  }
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
    <el-select v-model="filters.status" clearable placeholder="生命周期"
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
    <el-select v-model="filters.exceptional" clearable placeholder="所有任务"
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
      :width="session.user?.role === 'admin' ? 190 : 110"
      ><template #default="{ row }"
        ><el-button text type="primary" @click="show(row.id)"
          >查看结果</el-button
        ><el-button
          v-if="
            session.user?.role === 'admin' &&
            ['CREATED', 'QUEUED', 'RUNNING'].includes(row.status)
          "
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
  <el-dialog
    v-model="reportOpen"
    :title="`任务 #${reportId} 报告`"
    width="94%"
    destroy-on-close
    ><ResultsPanel v-if="reportOpen" :task-id="reportId"
  /></el-dialog>
</template>
