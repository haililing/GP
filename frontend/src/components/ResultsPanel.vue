<script setup lang="ts">
/**
 * 任务执行结果详情与证据检视组件（ResultsPanel.vue）。
 *
 * 职责概述：
 * 1. 加载并轮询任务执行状态与环境数据恢复进度（data_restore），展示汇总指标、业务板块进度条（SectionBar）及按轮次分组的用例结果。
 * 2. 自动定位首个失败或中断步骤（firstFailedStep），联动展示期望/实测证据、运行日志与遮罩后的现场截图预览。
 * 3. 提供任务取消、六维 UI 质量发现面板（QualityPanel）切换及同源 Word 验收报告导出（exportDocx）。
 */

import { computed, nextTick, ref, watch, onUnmounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { api, all, http, errorMessage, download } from "../api";
import { positiveId } from "../navigation";
import { canCancelTask, requestTaskCancellation } from "../taskActions";
import QualityPanel from "./QualityPanel.vue";
import SectionBar from "./SectionBar.vue";
import { advancedMode } from "../uiState";
const props = defineProps<{
  taskId: number;
  canExecute?: boolean;
  actorId?: number;
  canCancelAny?: boolean;
}>();
const emit = defineEmits<{ project: [id: number] }>();
const route = useRoute(),
  router = useRouter();
const report = ref<any>(null),
  logs = ref<any[]>([]),
  busy = ref(false),
  loadError = ref("");
const action = ref<"submit" | "cancel" | null>(null);
const image = ref(""),
  imageOpen = ref(false),
  activeCase = ref("");
const selectedStep = ref<number | null>(null);

// region 结果查看 · 任务结果与当前选择
let timer: ReturnType<typeof setTimeout> | undefined;
let generation = 0;
const task = computed(() => report.value?.task);
const ownsTask = computed(
  () => props.canExecute && props.actorId != null && task.value?.created_by === props.actorId,
);
const canSubmit = computed(() => ownsTask.value && task.value?.status === "CREATED");
const canCancel = computed(
  () => (props.canCancelAny || ownsTask.value) && canCancelTask(task.value?.status),
);
const summary = computed(() => report.value?.summary);

// cases 包含本次运行的用例实例。同一用例在不同轮次可能出现多次，
// 选择时要按运行实例区分。
const cases = computed<any[]>(() => report.value?.cases || []);
// 同一用例在多轮执行里可能结果不同，按轮次分开才能找到当时的步骤。
const casesByRound = computed(() =>
  [...cases.value].sort(
    (a, b) => (a.repeat_no ?? Infinity) - (b.repeat_no ?? Infinity) || a.case_no - b.case_no,
  ),
);
// 从汇总定位到第一个实际失败的动作，跳过的后续步骤通常只是连带结果。
const firstFailedStep = computed(() => {
  let firstInterrupted;
  for (const item of cases.value) {
    for (const step of item.steps || []) {
      // 优先显示明确失败的步骤。如果没有找到失败动作，才回退到已经记录的中断位置。
      if (step.status === "FAIL") return { item, step };
      if (!firstInterrupted && step.status === "INTERRUPTED") firstInterrupted = { item, step };
    }
  }
  return firstInterrupted;
});

// 从失败步骤的证据中寻找期望与实测，便于用户区分“没找到目标”和“找到了但内容不对”。
const failureComparison = computed(() => {
  const step = firstFailedStep.value?.step;
  const evidence = step?.evidence;
  if (!evidence) return;
  const comparison = [
    evidence.assertion,
    evidence.wait,
    evidence.selection,
    evidence.response,
  ].find(
    (entry) =>
      entry &&
      entry.passed !== true &&
      (Object.hasOwn(entry, "expected") || Object.hasOwn(entry, "actual")),
  );
  if (!comparison) return;
  const visibility = comparison.kind === "visible" || comparison.kind === "hidden";
  const actual = comparison.actual;
  if (actual?.key_field) {
    const record = `${actual.key_field} = ${actual.key_value}`;
    const expected = actual.column
      ? `${record} 的${actual.column}${comparison.kind === "cell_equals" ? "等于" : "包含"}「${comparison.expected}」`
      : `${record} ${comparison.kind === "row_missing" ? "应不存在" : "应唯一存在"}`;
    return { expected, actual: actual.problem || (actual.column && actual.count === 1
      ? `${actual.column}为「${actual.value}」` : `匹配到 ${actual.count} 行`) };
  }
  if (comparison.kind === "row_count") {
    return { expected: `当前页合计 ${comparison.expected} 行`, actual: actual?.problem || `当前页合计 ${actual?.count} 行` };
  }
  if (visibility && typeof actual?.visible === "boolean") {
    const element = step.snapshot?.element?.name;
    const target = element ? `「${element}」` : "目标元素";
    const matched = actual.match_count;
    return {
      expected: `${target}应${comparison.kind === "visible" ? "可见" : "隐藏"}`,
      actual:
        matched === 0
          ? "未找到元素"
          : matched > 1
            ? `匹配到 ${matched} 个元素，无法唯一定位`
            : actual.visible
              ? "元素可见"
              : "元素不可见",
    };
  }
  return comparison;
});
const probe = computed(() => report.value?.probe_result);
/** 数据恢复是任务收尾后的独立动作：它成功与否不改变测试结论，也不该混进结论标签。 */
// 将恢复状态转换为中文。业务执行完毕后数据可能仍在恢复，不能只看生命周期。
const DATA_RESTORE_LABELS: Record<string, string> = {
  PENDING: "等待恢复完成",
  RESTORED: "已恢复",
  FAILED: "恢复失败",
  NOT_RUN: "未执行恢复",
};
const restoreStatus = computed(() => {
  // 没有恢复记录的旧任务不应显示“失败”。只有后端给出状态时才映射成中文提示。
  const status = report.value?.data_restore?.status;
  return typeof status === "string" && DATA_RESTORE_LABELS[status] ? status : "";
});
const restoreLabel = computed(() => DATA_RESTORE_LABELS[restoreStatus.value] || "");
const restoreTone = computed(() => {
  if (restoreStatus.value === "RESTORED") return "success";
  if (restoreStatus.value === "FAILED") return "danger";
  if (restoreStatus.value === "PENDING") return "warning";
  return "info";
});
// 后台恢复可能晚于业务结果，决定是否继续等待更新时还要检查恢复状态。
const restorePending = computed(() => restoreStatus.value === "PENDING");

/** 板块头：只在"这一段的板块名与上一步不同"时返回。
 *
 *  报告要答的是"第 3 个板块卡住了"，而不是"第 23 步失败了"——前者让人知道去哪一页看，
 *  后者只告诉你有一个动作红。板块名随快照冻结，历史任务的分类不会因为后来改名而变。
 */
// endregion

// region 结果查看 · 步骤分组与证据展示
function sectionHead(steps: any[], rawIndex: number | string) {
  const index = Number(rawIndex);
  const step = steps[index];
  const name = ((step?.section || "") as string).trim();
  if (!name) return null;

  // 前一步与当前步骤同名说明已经显示过板块标题，不要在每个步骤上重复显示。
  const prev = steps[index - 1];
  if (prev && ((prev.section || "") as string).trim() === name) return null;
  const block: any[] = [];

  // 从板块第一步向后读取，遇到另一个板块就停止。统计只针对这一段连续的步骤。
  for (let i = index; i < steps.length; i += 1) {
    if (((steps[i].section || "") as string).trim() !== name) break;
    block.push(steps[i]);
  }
  const count = (status: string) => block.filter((row) => row.status === status).length;
  return {
    name,
    total: block.length,
    from: block[0].step_no,
    to: block[block.length - 1].step_no,
    pass: count("PASS"),
    fail: count("FAIL"),
    skipped: count("SKIPPED"),
  };
}
/** 每个用例的板块摘要，给进度条用：一段一条，带通过/失败数。 */
// 板块便于按操作阶段浏览，原有步骤顺序和结果仍按这次执行记录展示。
function caseSections(steps: any[]) {
  const out: {
    name: string;
    steps: number;
    from: number;
    to: number;
    pass: number;
    fail: number;
    skipped: number;
  }[] = [];
  for (let index = 0; index < steps.length; index += 1) {
    const head = sectionHead(steps, index);
    if (!head) continue;
    out.push({
      name: head.name,
      steps: head.total,
      from: head.from,
      to: head.to,
      pass: head.pass,
      fail: head.fail,
      skipped: head.skipped,
    });
  }
  return out;
}

/** 点进度条 → 滚到那一段的第一行：与编辑器同一个手势，少学一次。 */
function scrollToSection(caseId: number, name: string) {
  const result = document.getElementById(`result-case-${caseId}`);
  const heads = Array.from(result?.querySelectorAll(".result-block") ?? []);
  const target = heads.find((node) => node.querySelector("strong")?.textContent === name);
  target?.scrollIntoView({ behavior: "smooth", block: "start" });
}

// 可视化测试报告按状态计数绘制分布图。通过、失败、跳过和中断都属于已收尾的结果，只有通过项计入通过率的分子。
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
const selectedCase = computed(() => cases.value.find((c) => activeCase.value === String(c.id)));
// 根据选中的用例或步骤缩小日志范围，方便对照具体错误和时间。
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
  return value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
}
function percent(value: number | null) {
  return value === null ? "无可统计用例" : `${(value * 100).toFixed(1)}%`;
}
function displayEvidence(value: unknown) {
  if (value === "") return "空字符串";
  return typeof value === "string" ? value : JSON.stringify(value);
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
// endregion

// region 结果查看 · 报告轮询与选中项同步
// 任务详情页传入 taskId。load 同时请求 task_results 和 task_logs，再根据路由中的用例、步骤编号恢复选中项。
// 查看测试结果与报告时并行加载统计明细和运行日志。任务未结束或环境仍在恢复时继续轮询。
async function load() {
  if (timer) clearTimeout(timer);

  // 每次请求取一个递增的序号。后发的请求会使旧序号失效，防止较慢的网络响应覆盖新数据。
  const current = ++generation;
  busy.value = true;
  try {
    // 结果查看 · 并行读取报告和日志
    // r 提供统计、用例与步骤，l 提供按顺序排列的运行事件。两份响应属于同一个 taskId。
    const [r, l] = await Promise.all([
      api("get", `/tasks/${props.taskId}/results`),
      all(`/tasks/${props.taskId}/logs`),
    ]);
    if (current !== generation) return;

    // 只有首次加载需要主动定位。后续刷新保持用户当前位置，避免阅读日志时页面自动跳回顶部。
    const firstLoad = !report.value;
    report.value = r;
    logs.value = l;
    loadError.value = "";
    await applySelection(firstLoad);
  } catch (e) {
    if (current === generation) loadError.value = errorMessage(e);
  } finally {
    if (current === generation) {
      busy.value = false;
      // 任务还在执行或数据仍在恢复时安排下一轮读取，结果稳定后停止定时刷新。
      if (["QUEUED", "RUNNING"].includes(task.value?.status) || restorePending.value) {
        timer = setTimeout(load, 3000);
      }
    }
  }
}
async function applySelection(scroll = true) {
  // 地址栏中的用例和步骤编号用于恢复选中项。用户刷新详情页时无需再从头寻找上次看的一步。
  const caseId = positiveId(route.query.case),
    stepId = positiveId(route.query.step);
  const row = cases.value.find((c) => c.id === caseId);
  activeCase.value = row ? String(row.id) : "";
  selectedStep.value = stepId && row?.steps?.some((s: any) => s.id === stepId) ? stepId : null;
  if (!scroll || !row) return;

  // 等 Vue 将选中步骤渲染到页面后再滚动，否则浏览器可能还找不到对应节点。
  await nextTick();
  const target = selectedStep.value ? `result-step-${selectedStep.value}` : `result-case-${row.id}`;
  document.getElementById(target)?.scrollIntoView?.({ block: "nearest" });
}
async function selectCase(value: (string | number)[] | string | number) {
  const caseId = Array.isArray(value) ? value[0] : value;
  activeCase.value = caseId ? String(caseId) : "";
  selectedStep.value = null;
  await router.replace({
    query: {
      ...route.query,
      task: undefined,
      case: activeCase.value || undefined,
      step: undefined,
    },
  });
}
// 结果查看 · 定位具体步骤
// 从失败摘要跳转时，既要切到对应的用例，也要定位到该用例里的具体步骤。
async function focusStep(item: any, step: any) {
  activeCase.value = String(item.id);
  selectedStep.value = step.id;
  await router.replace({
    query: { ...route.query, task: undefined, case: item.id, step: step.id },
  });
}
async function clearSelection() {
  activeCase.value = "";
  selectedStep.value = null;
  await router.replace({
    query: { ...route.query, task: undefined, case: undefined, step: undefined },
  });
}

// 换任务时清空旧报告和选中项。上一条任务的步骤编号不能直接解释新任务里的记录。
watch(
  () => props.taskId,
  () => {
    report.value = null;
    loadError.value = "";
    activeCase.value = "";
    selectedStep.value = null;
    load();
  },
  { immediate: true },
);
watch(
  () => task.value?.project_id,
  (projectId) => {
    if (typeof projectId === "number") emit("project", projectId);
  },
);
watch(
  () => [route.query.case, route.query.step],
  () => applySelection(),
);
onUnmounted(() => {
  generation++;
  if (timer) clearTimeout(timer);
  if (image.value) URL.revokeObjectURL(image.value);
});
// endregion

// region 结果查看 · 失败截图、任务操作与 Word 导出
// 按产物编号读取执行时保存的截图，避免重新访问业务页面改变现场。
async function screenshot(id: number) {
  try {
    const res = await http.get(`/artifacts/${id}`, { responseType: "blob" });

    // 新截图会生成新的临时链接。替换前释放旧链接，避免来回看图时积累无用的图片数据。
    if (image.value) URL.revokeObjectURL(image.value);
    image.value = URL.createObjectURL(res.data);
    imageOpen.value = true;
  } catch (e: any) {
    // 图片下载请求指定了二进制返回类型，失败时错误信息也可能被包成 Blob，
    // 需要先还原才能显示。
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
// 执行任务 · 提交已有草稿
async function submit() {
  // 只提交已有草稿。重试提交时沿用原任务编号，避免重复创建。
  if (!canSubmit.value || action.value) return;
  action.value = "submit";
  try {
    await api("post", `/tasks/${props.taskId}/submit`, {});
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    action.value = null;
  }
}
// 执行任务 · 请求终止运行
// 取消请求发出后重新拉取任务状态，运行中的任务还要等待 Worker 确认。
async function cancel() {
  if (!canCancel.value || task.value?.progress?.cancel_pending || action.value) return;
  action.value = "cancel";
  try {
    if (await requestTaskCancellation(props.taskId)) await load();
  } finally {
    action.value = null;
  }
}
const exporting = ref(false);
// 结果查看 · 导出 Word 报告
// 下载当前任务的 Word 报告，统计与步骤证据由后端根据同一批执行结果生成。
async function exportDocx() {
  exporting.value = true;
  try {
    await download(`/tasks/${props.taskId}/report.docx`, `验收报告-任务${props.taskId}.docx`);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    exporting.value = false;
  }
}
// endregion
</script>
<template>
  <div v-if="loadError" class="section-toolbar" role="status">
    <el-alert :title="loadError" type="error" :closable="false" show-icon />
    <el-button v-if="!task" @click="load">重试</el-button>
  </div>
  <p v-if="busy && !task && !loadError" role="status" class="muted">正在加载任务详情…</p>
  <div v-if="task && summary" :aria-busy="busy" class="task-report">
    <div class="section-toolbar report-heading">
      <div>
        <span class="eyebrow"
          >{{ task.kind === "LOCATOR_CHECK" ? "定位诊断" : "业务执行" }}</span
        >
        <h2>
          {{ names[summary.conclusion] }}
          <el-tag :type="tone(summary.conclusion)">{{
            summary.conclusion
          }}</el-tag>
        </h2>
      </div>
      <div class="report-actions">
        <el-button :loading="exporting" @click="exportDocx">导出 Word</el-button
        ><el-button @click="load">刷新结果</el-button
        ><el-button
          v-if="canSubmit"
          type="primary"
          :loading="action === 'submit'"
          :disabled="action === 'cancel'"
          @click="submit"
          >提交执行</el-button
        ><el-button
          v-if="canCancel"
          type="danger"
          plain
          :loading="action === 'cancel'"
          :disabled="task.progress?.cancel_pending || action === 'submit'"
          @click="cancel"
          >{{ task.progress?.cancel_pending ? "取消中" : "取消任务" }}</el-button
        >
      </div>
    </div>
    <p class="muted">
      生命周期：{{ names[task.status] }} / {{ task.status }} ·
      {{ summary.final ? "最终统计" : "尚未收尾" }} · 运行标识
      {{ task.run_id || "—" }}
      <span v-if="cases[0]?.browser"> · 浏览器 {{ cases[0].browser }}</span>
      <span v-if="task.environment_code"> · 环境 {{ task.environment_code }}</span>
    </p>
    <div v-if="restoreStatus" class="data-restore" role="status" aria-label="数据恢复">
      <span>数据恢复</span>
      <el-tag :type="restoreTone" effect="plain">{{ restoreLabel }}</el-tag>
    </div>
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
    <section v-if="firstFailedStep" class="failure-summary" data-testid="first-failed-step">
      <div class="section-toolbar">
        <h3>{{ firstFailedStep.step.status === "FAIL" ? "首个失败步骤" : "首个中断步骤" }}</h3>
        <el-button
          link
          type="danger"
          @click="focusStep(firstFailedStep.item, firstFailedStep.step)"
        >
          查看步骤与日志
        </el-button>
      </div>
      <p class="failure-where">
        <span v-if="firstFailedStep.item.repeat_no != null">第 {{ firstFailedStep.item.repeat_no }} 轮 · </span>
        {{ firstFailedStep.item.case_name }} ·
        第 {{ firstFailedStep.step.step_no }} 步 {{ firstFailedStep.step.keyword_code }}
      </p>
      <p v-if="firstFailedStep.step.error_code || firstFailedStep.step.message">
        {{ [firstFailedStep.step.error_code, firstFailedStep.step.message].filter(Boolean).join(" · ") }}
      </p>
      <dl v-if="failureComparison" class="failure-comparison">
        <div v-if="Object.hasOwn(failureComparison, 'expected')">
          <dt>预期</dt>
          <dd>{{ displayEvidence(failureComparison.expected) }}</dd>
        </div>
        <div v-if="Object.hasOwn(failureComparison, 'actual')">
          <dt>实测</dt>
          <dd>{{ displayEvidence(failureComparison.actual) }}</dd>
        </div>
      </dl>
    </section>
    <!-- 统计卡、状态分布与耗时均取自任务汇总，不能用当前展开的用例数作分母。 -->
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
    <QualityPanel
      :readonly="!canExecute"
      :task-id="props.taskId"
      :functional="summary.conclusion"
      :quality="report.quality"
      :show-advanced="advancedMode"
    />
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
    <div v-if="cases.length && task.kind !== 'LOCATOR_CHECK'" class="case-run-summary">
      <table aria-label="用例执行明细">
        <thead>
          <tr>
            <th scope="col">轮次</th>
            <th scope="col">用例</th>
            <th scope="col">结果</th>
            <th scope="col">耗时</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in casesByRound" :key="item.id">
            <td>{{ item.repeat_no == null ? "—" : `第 ${item.repeat_no} 轮` }}</td>
            <td>
              <el-button
                link
                type="primary"
                :aria-pressed="activeCase === String(item.id)"
                @click="selectCase(item.id)"
              >{{ item.case_name }}</el-button>
            </td>
            <td><el-tag :type="tone(item.status)">{{ names[item.status] || item.status }}</el-tag></td>
            <td>{{ item.duration_ms == null ? "—" : `${item.duration_ms} ms` }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <nav v-else-if="cases.length" class="report-navigation" aria-label="报告导航">
      <el-button
        v-for="item in cases"
        :key="item.id"
        size="small"
        :type="activeCase === String(item.id) ? 'primary' : 'default'"
        @click="selectCase(item.id)"
        >{{ item.case_no }}. {{ item.case_name }} ·
        {{ names[item.status] }}</el-button
      >
    </nav>
    <el-empty v-if="!cases.length" description="暂无计划执行结果" />
    <el-collapse accordion :model-value="activeCase" @update:model-value="selectCase">
      <el-collapse-item
        v-for="item in cases"
        :key="item.id"
        :id="`result-case-${item.id}`"
        :name="String(item.id)"
      >
        <template #title
          ><div class="case-title">
            <span v-if="item.repeat_no != null && task.kind !== 'LOCATOR_CHECK'" class="muted">
              第 {{ item.repeat_no }} 轮
            </span>
            <el-tag :type="tone(item.status)">{{ names[item.status] }}</el-tag
            ><strong>{{ item.case_name }}</strong
            ><span class="muted">{{ item.duration_ms ?? "—" }} ms</span>
          </div></template
        >
        <p class="muted">
          用例运行 {{ item.case_run_id }} · {{ date(item.started_at) }} →
          {{ date(item.finished_at) }}
        </p>
        <!-- 板块结论条：与编辑器同一个组件、同一个顺序。
             演示时先看这一条——哪一段过、哪一段红，一眼就够。 -->
        <SectionBar
          :sections="caseSections(item.steps)"
          compact
          @pick="scrollToSection(item.id, $event)"
        />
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
        <!-- 按执行实例展开步骤，将期望参数与实测证据放在一起，方便核对失败原因。 -->
        <div
          v-for="(step, stepIndex) in item.steps"
          :key="step.id"
        >
          <div v-if="sectionHead(item.steps, stepIndex)" class="result-block">
            <strong>{{ sectionHead(item.steps, stepIndex)!.name }}</strong>
            <span class="muted">
              第 {{ sectionHead(item.steps, stepIndex)!.from }}–{{
                sectionHead(item.steps, stepIndex)!.to
              }}
              步 · {{ sectionHead(item.steps, stepIndex)!.total }} 个操作
            </span>
            <el-tag size="small" type="success" v-if="sectionHead(item.steps, stepIndex)!.pass"
              >通过 {{ sectionHead(item.steps, stepIndex)!.pass }}</el-tag
            >
            <el-tag size="small" type="danger" v-if="sectionHead(item.steps, stepIndex)!.fail"
              >失败 {{ sectionHead(item.steps, stepIndex)!.fail }}</el-tag
            >
            <el-tag
              size="small"
              type="info"
              v-if="sectionHead(item.steps, stepIndex)!.skipped"
              >跳过 {{ sectionHead(item.steps, stepIndex)!.skipped }}</el-tag
            >
          </div>
          <div
            :id="`result-step-${step.id}`"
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
              <el-tag
                v-if="step.session && step.session !== 'default'"
                size="small"
                type="warning"
                effect="plain"
                :title="`会话 ${step.session}：与 default 并列的另一个登录态`"
                >{{ step.session }}</el-tag
              >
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

<style scoped>
.report-heading,
.report-actions {
  flex-wrap: wrap;
}

.report-actions {
  display: flex;
  gap: 8px;
}

.report-actions .el-button {
  margin-left: 0;
}

.data-restore {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 10px 0 4px;
  font-weight: 600;
}

.failure-summary {
  padding: 16px;
  margin: 18px 0;
  border: 1px solid var(--el-color-danger-light-7);
  border-radius: 12px;
  background: var(--el-color-danger-light-9);
}

.failure-summary .section-toolbar {
  flex-wrap: wrap;
  margin: 0 0 8px;
}

.failure-summary h3 {
  margin: 0;
}

.failure-where {
  font-weight: 600;
}

.failure-comparison {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 12px;
  margin-bottom: 0;
}

.failure-comparison > div {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--el-bg-color);
}

.failure-comparison dt {
  font-weight: 600;
}

.failure-comparison dd {
  margin: 4px 0 0;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.case-run-summary {
  margin: 16px 0;
  overflow-x: auto;
}

.case-run-summary table {
  width: 100%;
  border-collapse: collapse;
}

.case-run-summary :is(th, td) {
  padding: 9px 10px;
  text-align: left;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.case-run-summary :is(th, td):not(:nth-child(2)) {
  white-space: nowrap;
}

.case-run-summary .el-button {
  height: auto;
  white-space: normal;
  text-align: left;
}
</style>
