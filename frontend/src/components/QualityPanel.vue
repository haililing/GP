<script setup lang="ts">
// QualityPanel.vue　任务详情中的质量检查区。
// 业务通过率和质量判定分开显示，先看新增问题，再查看具体证据。

import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, all, errorMessage } from "../api";
import { createArtifactLoader } from "../artifacts";

const props = defineProps<{
  taskId: number;
  readonly?: boolean;
  functional: string;
  quality: any;
  /** 「状态 / 次数 / 缺陷」三列属于治理视角（finding 流转 + 缺陷立项），
   *  默认整列不渲染——只留维度、规则、严重级、现象与明细。
   *  缺陷模块本身按 design-v3 的策略默认隐藏，写入入口也必须跟着藏，
   *  否则导航里藏了、结果面板里照样能点，等于没藏。 */
  showAdvanced?: boolean;
}>();

const showAdvancedColumns = computed(() => props.showAdvanced === true);

const findings = ref<any[]>([]),
  diffs = ref<any[]>([]),
  busy = ref(false);
const loader = createArtifactLoader();
const baselineImages = ref<Record<string, string>>({});
const actualImages = ref<Record<string, string>>({});
const diffImages = ref<Record<string, string>>({});

const summary = computed(() => props.quality?.summary || null);
// 优先使用任务结算时保存的统计，兼容没有完整摘要的历史结果。
const counts = computed(() => summary.value?.counts || props.quality?.counts || {});

// 旧任务把元素越界描述成文档宽度超限。仅修正展示，原始测量值仍在明细中。
function findingTitle(row: any) {
  if (row.rule_id !== "layout.overflow_x" || !row.detail?.samples?.length) return row.title;
  return row.title.replace(/下横向溢出（内容宽 \d+ > 视口 \d+）$/, "下有元素横向超出视口边界");
}
const newBySeverity = computed<Record<string, number>>(
  () => counts.value.new_by_severity || {},
);
const reasons = computed<string[]>(() => summary.value?.reasons || []);
const status = computed(() => props.quality?.status || null);
const pendingDiffs = computed(() =>
  diffs.value.filter((row) => row.reason === "OVER_THRESHOLD"),
);
const hasAnything = computed(
  () => (counts.value.total || 0) > 0 || diffs.value.length > 0,
);

const severityTone: Record<string, string> = {
  BLOCKER: "danger",
  MAJOR: "warning",
  MINOR: "info",
  INFO: "info",
};
const statusTone: Record<string, string> = {
  PASS: "success",
  WARN: "warning",
  FAIL: "danger",
};
const dimensionName: Record<string, string> = {
  FUNCTIONAL: "功能",
  VISUAL: "视觉",
  LAYOUT: "布局",
  A11Y: "可访问",
  PERF: "性能",
  RUNTIME: "运行时",
};
const findingStatusName: Record<string, string> = {
  NEW: "新增",
  EXISTING: "存量",
  FIXED: "已修复",
  ACCEPTED: "已接收",
  IGNORED: "已忽略",
};

function date(value: any) {
  return value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
}
function ratio(value: number) {
  return `${(Number(value || 0) * 100).toFixed(3)}%`;
}

async function load() {
  busy.value = true;
  try {
    const [f, d] = await Promise.all([
      all(`/tasks/${props.taskId}/findings`),
      all(`/tasks/${props.taskId}/visual`),
    ]);
    findings.value = f;
    diffs.value = d;
    await loadImages(d);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}

// 基线图、本次图和差异图分别加载，查看时注意它们对应同一个比较记录。
async function loadImages(rows: any[]) {
  const baseline: Record<string, string> = { ...baselineImages.value };
  const actual: Record<string, string> = { ...actualImages.value };
  const diff: Record<string, string> = { ...diffImages.value };
  await Promise.all(
    rows.map(async (row) => {
      const key = String(row.id);
      try {
        if (!actual[key]) actual[key] = await loader.url(row.actual_artifact_id);
        if (row.diff_artifact_id && !diff[key])
          diff[key] = await loader.url(row.diff_artifact_id);
      } catch {
        /* 图片取不到不影响文字结论 */
      }
    }),
  );
  baselineImages.value = baseline;
  actualImages.value = actual;
  diffImages.value = diff;
}

// 接受视觉差异会影响后续比较使用的参照，不能通过此操作改变过去的业务执行结果。
async function accept(row: any) {
  try {
    await ElMessageBox.confirm(
      `把这次实拍接收为新基线？页面 ${row.baseline_id ? "#" + row.baseline_id : ""} 将以这张图为参照。`,
      "接收为基线",
      { type: "warning", confirmButtonText: "接收", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    const result = await api("post", `/visual-diffs/${row.id}/accept`, {});
    ElMessage.success(`已生成基线 v${result.version}`);
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

async function fileDefect(row: any) {
  try {
    const defect = await api("post", `/projects/${row.project_id}/defects`, {
      finding_id: row.id,
    });
    ElMessage.success(`已立项 ${defect.code}`);
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

watch(() => props.taskId, load);
onMounted(load);
onUnmounted(() => loader.revoke());
</script>

<template>
  <section class="quality-panel" v-loading="busy" aria-label="质量结论">
    <div class="quality-strip">
      <div class="conclusion-cell">
        <small>功能结论</small><strong>{{ functional }}</strong>
      </div>
      <div class="conclusion-cell">
        <small>质量结论</small>
        <strong>
          <el-tag v-if="status" :type="statusTone[status] || 'info'">{{
            status
          }}</el-tag>
          <span v-else class="muted">—</span>
        </strong>
      </div>
      <div class="conclusion-detail">
        <template v-if="status">
          <span class="muted">
            新增 {{ counts.new || 0 }}（严重
            {{ (newBySeverity.BLOCKER || 0) + (newBySeverity.MAJOR || 0) }} ·
            次要 {{ newBySeverity.MINOR || 0 }}）· 存量
            {{ counts.existing || 0 }} · 已修复 {{ counts.fixed || 0 }}
          </span>
          <div v-for="line in reasons" :key="line" class="reason-line">
            {{ line }}
          </div>
        </template>
        <span v-else class="muted"
          >该任务产生于质量维度上线之前，没有质量结论（不是 PASS）。</span
        >
      </div>
    </div>

    <el-empty
      v-if="status && !hasAnything"
      description="本次运行没有产生质量发现"
    />

    <template v-if="findings.length">
      <h3 class="subheading">
        质量发现 <small class="muted">{{ findings.length }} 条</small>
      </h3>
      <el-table :data="findings" size="small" empty-text="无">
        <el-table-column label="维度" width="90">
          <template #default="{ row }">{{
            dimensionName[row.dimension] || row.dimension
          }}</template>
        </el-table-column>
        <el-table-column prop="rule_id" label="规则" width="190" />
        <el-table-column label="严重级" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="severityTone[row.severity] || 'info'">{{
              row.severity
            }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="现象" show-overflow-tooltip>
          <template #default="{ row }">{{ findingTitle(row) }}</template>
        </el-table-column>
        <el-table-column v-if="showAdvancedColumns" label="状态" width="90">
          <template #default="{ row }">{{
            findingStatusName[row.status] || row.status
          }}</template>
        </el-table-column>
        <el-table-column
          v-if="showAdvancedColumns"
          prop="occurrences"
          label="次数"
          width="70"
        />
        <el-table-column v-if="showAdvancedColumns" label="缺陷" width="96">
          <template #default="{ row }">
            <el-button
              v-if="!readonly && row.status !== 'FIXED' && !row.defect_id"
              text
              size="small"
              @click="fileDefect(row)"
              >提缺陷</el-button
            >
            <span v-else class="muted small">{{
              row.defect_id ? "已立项" : "—"
            }}</span>
          </template>
        </el-table-column>
        <el-table-column type="expand">
          <template #default="{ row }">
            <pre class="detail-json">{{ JSON.stringify(row.detail, null, 2) }}</pre>
          </template>
        </el-table-column>
      </el-table>
    </template>

    <template v-if="diffs.length">
      <h3 class="subheading">
        视觉比对
        <small class="muted"
          >{{ diffs.length }} 次未通过比对 · 待审 {{ pendingDiffs.length }}</small
        >
      </h3>
      <div v-for="row in diffs" :key="row.id" class="visual-row">
        <div class="visual-meta">
          <el-tag
            size="small"
            :type="row.reason === 'ACCEPTED' ? 'success' : 'warning'"
            >{{ row.reason === "ACCEPTED" ? "已接收" : "待审" }}</el-tag
          >
          <span>差异 {{ ratio(row.diff_ratio) }}</span>
          <span class="muted"
            >{{ row.pixel_diff }} / {{ row.pixel_total }} 像素 · 最大区域
            {{ row.max_region_px }} px · {{ date(row.created_at) }}</span
          >
          <el-button
            v-if="!readonly && row.reason !== 'ACCEPTED'"
            size="small"
            type="primary"
            @click="accept(row)"
            >接收为基线</el-button
          >
        </div>
        <div class="visual-figures">
          <figure>
            <img :src="actualImages[String(row.id)]" alt="本次实拍" />
            <figcaption>本次实拍</figcaption>
          </figure>
          <figure>
            <img :src="diffImages[String(row.id)]" alt="差异图" />
            <figcaption>差异（红色为变化像素）</figcaption>
          </figure>
        </div>
        <details v-if="row.regions?.length">
          <summary>{{ row.regions.length }} 处差异区域</summary>
          <pre class="detail-json">{{ JSON.stringify(row.regions, null, 2) }}</pre>
        </details>
      </div>
    </template>
  </section>
</template>

<style scoped>
.quality-panel {
  margin: 18px 0;
}
.quality-strip {
  display: flex;
  gap: 18px;
  align-items: stretch;
  padding: 14px 18px;
  border: 1px solid #e4dfec;
  border-radius: 10px;
  background: #fbfaff;
  flex-wrap: wrap;
}
.conclusion-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 130px;
}
.conclusion-cell small {
  color: #8a8199;
  font-size: 12px;
}
.conclusion-cell strong {
  font-size: 20px;
}
.conclusion-detail {
  flex: 1;
  min-width: 260px;
}
.reason-line {
  color: #5d5568;
  font-size: 13px;
  margin-top: 4px;
}
.visual-row {
  border: 1px solid #ece7f3;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.visual-meta {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  font-size: 13px;
}
.visual-figures {
  display: flex;
  gap: 12px;
  margin-top: 10px;
  flex-wrap: wrap;
}
.visual-figures figure {
  margin: 0;
  flex: 1;
  min-width: 240px;
}
.visual-figures img {
  width: 100%;
  border: 1px solid #ece7f3;
  border-radius: 6px;
  display: block;
}
.visual-figures figcaption {
  font-size: 12px;
  color: #8a8199;
  margin-top: 4px;
}
.detail-json {
  max-height: 260px;
  overflow: auto;
  font-size: 12px;
  background: #f7f5fb;
  padding: 8px;
  border-radius: 6px;
}
</style>
