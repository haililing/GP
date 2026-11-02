<script setup lang="ts">
import { computed, nextTick, ref, watch, onUnmounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, all, http, errorMessage } from "../api";
const props = defineProps<{ taskId: number }>();
const route = useRoute(),
  router = useRouter();
const report = ref<any>(null),
  logs = ref<any[]>([]),
  busy = ref(false);
const image = ref(""),
  imageOpen = ref(false),
  activeCases = ref<string[]>([]);
const selectedStep = ref<number | null>(null);
let timer: ReturnType<typeof setTimeout> | undefined;
let generation = 0;
const task = computed(() => report.value?.task);
const summary = computed(() => report.value?.summary);
const cases = computed<any[]>(() => report.value?.cases || []);
const probe = computed(() => report.value?.probe_result);
const distribution = computed(() =>
  [
    { key: "pass", label: "通过", color: "#57a88a" },
    { key: "fail", label: "失败", color: "#cf6675" },
    { key: "skipped", label: "跳过", color: "#b0a2c2" },
    { key: "interrupted", label: "中断", color: "#a36954" },
    { key: "pending", label: "待开始", color: "#ded9e7" },
    { key: "running", label: "运行", color: "#d1a557" },
  ].map((item) => ({ ...item, count: summary.value?.cases[item.key] || 0 })),
);
const selectedCase = computed(() =>
  cases.value.find((c) => activeCases.value.includes(String(c.id))),
);
const selectedLogs = computed(() =>
  logs.value.filter((entry) =>
    selectedStep.value
      ? entry.step_result_id === selectedStep.value
      : selectedCase.value
        ? entry.case_result_id === selectedCase.value.id
        : true,
  ),
);
const names: Record<string, string> = {
  CREATED: "待提交",
  QUEUED: "排队中",
  RUNNING: "执行中",
  COMPLETED: "已完成",
  FAILED: "任务失败",
  INTERRUPTED: "中断",
  CANCELLED: "已取消",
  PENDING: "待完成",
  PASS: "通过",
  FAIL: "失败",
  SKIPPED: "跳过",
  INCOMPLETE: "不完整",
  NO_RESULT: "无可统计用例",
};
function date(value: any) {
  return value
    ? new Date(value).toLocaleString("zh-CN", { hour12: false })
    : "—";
}
function percent(value: number | null) {
  return value === null ? "无可统计用例" : `${(value * 100).toFixed(1)}%`;
}
function tone(status: string) {
  return status === "PASS"
    ? "success"
    : ["FAIL", "FAILED", "INTERRUPTED", "INCOMPLETE"].includes(status)
      ? "danger"
      : ["PENDING", "QUEUED", "RUNNING"].includes(status)
        ? "warning"
        : "info";
}
async function load() {
  if (timer) clearTimeout(timer);
  const current = ++generation;
  busy.value = true;
  try {
    const [r, l] = await Promise.all([
      api("get", `/tasks/${props.taskId}/results`),
      all(`/tasks/${props.taskId}/logs`),
    ]);
    if (current !== generation) return;
    report.value = r;
    logs.value = l;
    if (["QUEUED", "RUNNING"].includes(r.task.status))
      timer = setTimeout(load, 3000);
    await applySelection();
  } catch (e) {
    if (current === generation) ElMessage.error(errorMessage(e));
  } finally {
    if (current === generation) busy.value = false;
  }
}
async function applySelection() {
  const caseId = Number(route.query.case),
    stepId = Number(route.query.step);
  const row = cases.value.find((c) => c.id === caseId);
  if (row) {
    activeCases.value = [String(row.id)];
    selectedStep.value = row.steps.some((s: any) => s.id === stepId)
      ? stepId
      : null;
  } else {
    activeCases.value = activeCases.value.filter((id) =>
      cases.value.some((c) => String(c.id) === id),
    );
    selectedStep.value = null;
  }
  await nextTick();
  if (selectedStep.value)
    document
      .getElementById(`result-step-${selectedStep.value}`)
      ?.scrollIntoView?.({ block: "nearest" });
}
async function selectCase(values: string[] | string | number) {
  activeCases.value = Array.isArray(values)
    ? values.map(String)
    : [String(values)];
  selectedStep.value = null;
  await router.replace({
    query: {
      ...route.query,
      task: props.taskId,
      case: activeCases.value[0],
      step: undefined,
    },
  });
}
async function focusStep(item: any, step: any) {
  activeCases.value = [String(item.id)];
  selectedStep.value = step.id;
  await router.replace({
    query: { ...route.query, task: props.taskId, case: item.id, step: step.id },
  });
}
async function clearSelection() {
  activeCases.value = [];
  selectedStep.value = null;
  await router.replace({
    query: { ...route.query, case: undefined, step: undefined },
  });
}
watch(
  () => props.taskId,
  () => {
    report.value = null;
    activeCases.value = [];
    selectedStep.value = null;
    load();
  },
  { immediate: true },
);
watch(() => [route.query.case, route.query.step], applySelection);
onUnmounted(() => {
  generation++;
  if (timer) clearTimeout(timer);
  if (image.value) URL.revokeObjectURL(image.value);
});
async function screenshot(id: number) {
  try {
    const res = await http.get(`/artifacts/${id}`, { responseType: "blob" });
    if (image.value) URL.revokeObjectURL(image.value);
    image.value = URL.createObjectURL(res.data);
    imageOpen.value = true;
  } catch (e: any) {
    if (e.response?.data instanceof Blob) {
      try {
        e.response.data = JSON.parse(await e.response.data.text());
      } catch {
        /* retain error */
      }
    }
    ElMessage.error(errorMessage(e));
  }
}
async function submit() {
  try {
    await api("post", `/tasks/${props.taskId}/submit`, {});
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
</script>
<template>
  <div v-if="task && summary" v-loading="busy" class="task-report">
    <div class="section-toolbar">
      <div>
        <span class="eyebrow"
          >TASK #{{ task.id }} ·
          {{ task.kind === "LOCATOR_CHECK" ? "定位诊断" : "业务执行" }}</span
        >
        <h2>
          {{ names[summary.conclusion] }}
          <el-tag :type="tone(summary.conclusion)">{{
            summary.conclusion
          }}</el-tag>
        </h2>
      </div>
      <div>
        <el-button @click="load">刷新结果</el-button
        ><el-button
          v-if="task.status === 'CREATED'"
          type="primary"
          @click="submit"
          >提交执行</el-button
        >
      </div>
    </div>
    <p class="muted">
      生命周期：{{ names[task.status] }} / {{ task.status }} ·
      {{ summary.final ? "最终统计" : "尚未收尾" }} · 运行标识
      {{ task.run_id || "—" }}
    </p>
    <div v-if="task.progress" class="section-toolbar" aria-label="实时执行进度">
      <span
        >用例 {{ task.progress.cases_completed }} /
        {{ task.progress.cases_total }} · 步骤
        {{ task.progress.steps_completed }} /
        {{ task.progress.steps_total }}</span
      >
      <span v-if="task.progress.current_case"
        >当前用例：{{ task.progress.current_case.name
        }}<span v-if="task.progress.current_step">
          · 第{{ task.progress.current_step.step_no }}步
          {{ task.progress.current_step.keyword_code }}</span
        ></span
      >
      <el-tag v-if="task.progress.cancel_pending" type="warning">取消中</el-tag>
    </div>
    <el-alert
      v-if="task.cancel_requested_at"
      :title="`取消请求：${date(task.cancel_requested_at)} · 原因：${task.cancel_reason}。已发生的业务动作不会撤销。`"
      type="warning"
      :closable="false"
    />
    <el-alert
      v-if="task.message"
      :title="task.message"
      :type="task.error_code ? 'error' : 'info'"
      :closable="false"
    />
    <div class="report-stats" aria-label="用例统计">
      <div>
        <small>{{
          task.kind === "LOCATOR_CHECK" ? "准备流程" : "计划用例"
        }}</small
        ><strong>{{ summary.cases.total }}</strong>
      </div>
      <div>
        <small>通过</small><strong>{{ summary.cases.pass }}</strong>
      </div>
      <div>
        <small>失败</small><strong>{{ summary.cases.fail }}</strong>
      </div>
      <div>
        <small>跳过 / 中断</small
        ><strong
          >{{ summary.cases.skipped }} / {{ summary.cases.interrupted }}</strong
        >
      </div>
      <div>
        <small>通过率 / 失败率</small
        ><strong
          >{{ percent(summary.cases.pass_rate) }} /
          {{ percent(summary.cases.fail_rate) }}</strong
        >
      </div>
    </div>
    <div
      v-if="summary.cases.total"
      class="result-distribution"
      role="img"
      aria-label="用例结果分布"
    >
      <span
        v-for="segment in distribution.filter((s) => s.count)"
        :key="segment.key"
        :style="{
          width: `${(segment.count / summary.cases.total) * 100}%`,
          background: segment.color,
        }"
        :title="`${segment.label} ${segment.count}`"
        >{{ segment.label }} {{ segment.count }}</span
      >
    </div>
    <p class="muted">
      待开始 {{ summary.cases.pending }} · 运行 {{ summary.cases.running }} ·
      已收尾 {{ summary.cases.completed }} /
      {{ summary.cases.total }}。步骤单列：{{ summary.steps.pass }} 通过 /
      {{ summary.steps.fail }} 失败 / {{ summary.steps.skipped }} 跳过 /
      {{ summary.steps.interrupted }} 中断，共 {{ summary.steps.total }} 步。
    </p>
    <div class="result-meta">
      <span>提交 {{ date(task.submitted_at) }}</span
      ><span>开始 {{ date(task.started_at) }}</span
      ><span
        >结束 {{ date(task.finished_at)
        }}{{
          summary.finished_time_basis === "DETECTION" ? "（检测/确认时间）" : ""
        }}</span
      >
    </div>
    <div class="result-meta">
      <span
        >排队 {{ summary.queue_wait_ms ?? "—" }} ms{{
          summary.queue_wait_final ? "" : "（累计）"
        }}</span
      ><span
        >任务墙钟
        {{ summary.task_duration_ms ?? summary.task_elapsed_ms ?? "—" }} ms{{
          summary.task_duration_ms === null ? "（进行中或未开始）" : ""
        }}</span
      ><span>步骤实际合计 {{ summary.step_duration_ms }} ms</span>
    </div>
    <section
      v-if="task.kind === 'LOCATOR_CHECK'"
      class="probe-result"
      aria-label="诊断结论"
    >
      <h3>
        定位观察
        <el-tag :type="probe?.success ? 'success' : 'warning'">{{
          probe ? (probe.success ? "唯一可见" : "未通过") : "等待观察"
        }}</el-tag>
      </h3>
      <p>
        {{ task.snapshot?.diagnostic?.target?.name }} ·
        {{ task.snapshot?.diagnostic?.target?.locator_type }}：{{
          task.snapshot?.diagnostic?.target?.locator_value
        }}
      </p>
      <template v-if="probe"
        ><p>
          已观察：{{ probe.executed ? "是" : "否" }} · 匹配数
          {{ probe.match_count ?? "—" }} · 可见
          {{ probe.visible === null ? "未判断" : probe.visible ? "是" : "否" }}
        </p>
        <p>{{ probe.error_code }} {{ probe.message }}</p>
        <p>
          URL：{{ probe.current_url || "—" }} · 截图
          {{ probe.screenshot_status }} {{ probe.screenshot_reason }}
        </p>
        <el-button
          v-if="probe.artifact_id"
          @click="screenshot(probe.artifact_id)"
          >查看诊断截图</el-button
        ></template
      >
      <p class="muted">
        下方用例统计仅表示准备流程结果；目标唯一可见仍需检查实际操作能力。
      </p>
    </section>
    <nav class="report-navigation" aria-label="报告导航">
      <el-button
        v-for="item in cases"
        :key="item.id"
        size="small"
        :type="activeCases.includes(String(item.id)) ? 'primary' : 'default'"
        @click="selectCase([String(item.id)])"
        >{{ item.case_no }}. {{ item.case_name }} ·
        {{ names[item.status] }}</el-button
      >
    </nav>
    <el-empty v-if="!cases.length" description="暂无计划执行结果" />
    <el-collapse :model-value="activeCases" @update:model-value="selectCase">
      <el-collapse-item
        v-for="item in cases"
        :key="item.id"
        :name="String(item.id)"
      >
        <template #title
          ><div class="case-title">
            <el-tag :type="tone(item.status)">{{ names[item.status] }}</el-tag
            ><strong>{{ item.case_name }}</strong
            ><span class="muted">{{ item.duration_ms ?? "—" }} ms</span>
          </div></template
        >
        <p class="muted">
          用例运行 {{ item.case_run_id }} · {{ date(item.started_at) }} →
          {{ date(item.finished_at) }}
        </p>
        <div class="report-navigation">
          <el-button
            v-for="step in item.steps"
            :key="step.id"
            size="small"
            @click="focusStep(item, step)"
            >{{ step.step_no }} {{ step.keyword_code }} ·
            {{ names[step.status] }}</el-button
          >
        </div>
        <div
          v-for="step in item.steps"
          :id="`result-step-${step.id}`"
          :key="step.id"
          class="result-step"
          :class="{ 'focused-step': selectedStep === step.id }"
        >
          <div class="section-toolbar">
            <div>
              <span class="step-number">{{ step.step_no }}</span
              ><strong>{{ step.keyword_code }}</strong>
              <el-tag size="small" :type="tone(step.status)">{{
                names[step.status]
              }}</el-tag>
              {{
                step.snapshot?.element?.name ||
                step.snapshot?.params?.path ||
                ""
              }}
            </div>
            <el-button text @click="focusStep(item, step)"
              >此步骤日志</el-button
            >
          </div>
          <p>
            {{ step.error_code ? step.error_code + " · " : ""
            }}{{ step.message || "未执行" }}
          </p>
          <div class="muted">
            {{ date(step.started_at) }} → {{ date(step.finished_at) }} ·
            {{ step.duration_ms ?? "—" }} ms<br />URL：{{
              step.current_url || "—"
            }}<br />截图：{{ step.screenshot_status }}
            {{ step.screenshot_reason || "" }}
            <el-button
              v-if="step.artifact_id"
              text
              type="primary"
              @click="screenshot(step.artifact_id)"
              >查看截图</el-button
            >
          </div>
          <details>
            <summary>提交时配置与实际参数</summary>
            <pre>{{ JSON.stringify(step.snapshot, null, 2) }}</pre>
          </details>
          <details v-if="Object.keys(step.evidence || {}).length">
            <summary>断言与前后状态实测</summary>
            <pre>{{ JSON.stringify(step.evidence, null, 2) }}</pre>
          </details>
        </div>
      </el-collapse-item>
    </el-collapse>
    <div class="section-toolbar">
      <h3 class="subheading">
        执行日志
        <small class="muted"
          >{{ selectedLogs.length }} / {{ logs.length }} 条 ·
          {{
            selectedStep ? "所选步骤" : selectedCase ? "所选用例" : "整个任务"
          }}</small
        >
      </h3>
      <el-button text @click="clearSelection">全部任务日志</el-button>
    </div>
    <div v-for="entry in selectedLogs" :key="entry.id" class="log-row">
      <time>{{ date(entry.created_at) }}</time
      ><el-tag
        size="small"
        :type="entry.level === 'ERROR' ? 'danger' : 'info'"
        >{{ entry.event }}</el-tag
      ><span
        >{{ entry.message }}
        <small v-if="entry.step_result_id"
          >· 步骤结果 #{{ entry.step_result_id }}</small
        ></span
      >
      <details v-if="Object.keys(entry.details || {}).length">
        <summary>日志明细</summary>
        <pre>{{ JSON.stringify(entry.details, null, 2) }}</pre>
      </details>
    </div>
  </div>
  <el-dialog v-model="imageOpen" title="执行证据" width="85%"
    ><img :src="image" alt="执行截图" style="width: 100%"
  /></el-dialog>
</template>
