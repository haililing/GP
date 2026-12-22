<script setup lang="ts">
// VisualReview.vue　视觉基线复核。
// 比较基线、本次截图和差异区域，帮助判断变化是否符合预期。

import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, all, errorMessage } from "../api";
import { createArtifactLoader } from "../artifacts";

const props = defineProps<{ projectId: number; readonly?: boolean }>();

const baselines = ref<any[]>([]),
  diffs = ref<any[]>([]),
  busy = ref(false),
  selected = ref<any[]>([]);
const loader = createArtifactLoader();
const baselineUrls = ref<Record<number, string>>({});
const compareOpen = ref(false),
  compareRow = ref<any>(null),
  compareUrls = ref<{ baseline: string; actual: string; diff: string }>({
    baseline: "",
    actual: "",
    diff: "",
  });
const viewOpen = ref(false),
  viewUrl = ref("");

const pending = computed(() =>
  diffs.value.filter((row) => row.reason === "OVER_THRESHOLD"),
);
const accepted = computed(() =>
  diffs.value.filter((row) => row.reason === "ACCEPTED"),
);
const baselineById = computed(() => {
  const map: Record<number, any> = {};
  for (const row of baselines.value) map[row.id] = row;
  return map;
});

function date(value: any) {
  return value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
}
function ratio(value: number) {
  return `${(Number(value || 0) * 100).toFixed(3)}%`;
}
function pageOf(row: any) {
  return baselineById.value[row.baseline_id]?.page_key || "—";
}
function shotOf(row: any) {
  return baselineById.value[row.baseline_id]?.shot_name || "page";
}

async function load() {
  busy.value = true;
  try {
    const [b, d] = await Promise.all([
      all(`/projects/${props.projectId}/visual/baselines`),
      all(`/projects/${props.projectId}/visual/diffs`),
    ]);
    baselines.value = b;
    diffs.value = d;
    selected.value = [];
    const urls: Record<number, string> = { ...baselineUrls.value };
    await Promise.all(
      b.map(async (row: any) => {
        if (urls[row.id]) return;
        try {
          urls[row.id] = await loader.url(row.artifact_id);
        } catch {
          /* 图片取不到不影响列表 */
        }
      }),
    );
    baselineUrls.value = urls;
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}

// 按同一条差异记录打开多张图，方便逐处对照。
async function openCompare(row: any) {
  const baseline = baselineById.value[row.baseline_id];
  compareRow.value = row;
  compareUrls.value = {
    baseline: baseline ? await loader.url(baseline.artifact_id) : "",
    actual: await loader.url(row.actual_artifact_id),
    diff: row.diff_artifact_id ? await loader.url(row.diff_artifact_id) : "",
  };
  compareOpen.value = true;
}

async function openBaseline(row: any) {
  viewUrl.value = await loader.url(row.artifact_id);
  viewOpen.value = true;
}

async function acceptOne(row: any) {
  try {
    await ElMessageBox.confirm(
      `把 ${pageOf(row)} 的这次实拍接收为新基线？`,
      "接收为基线",
      { type: "warning", confirmButtonText: "接收", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  await doAccept([row]);
}

async function acceptSelected() {
  if (!selected.value.length) return;
  const pages = selected.value.map((row) => pageOf(row)).join("、");
  try {
    await ElMessageBox.confirm(
      `接收 ${selected.value.length} 条变更：${pages}。接收后这些页面的新基线就是本次实拍。`,
      "批量接收",
      { type: "warning", confirmButtonText: "全部接收", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  await doAccept(selected.value);
}

// 用户确认后才提交接受操作，基线将作为后续执行的参照。
async function doAccept(rows: any[]) {
  let ok = 0;
  for (const row of rows) {
    try {
      await api("post", `/visual-diffs/${row.id}/accept`, {});
      ok += 1;
    } catch (e) {
      ElMessage.error(`${pageOf(row)}：${errorMessage(e)}`);
    }
  }
  if (ok) ElMessage.success(`已接收 ${ok} 条，基线版本已递增`);
  await load();
}

watch(() => props.projectId, load);
onMounted(load);
onUnmounted(() => loader.revoke());
</script>

<template>
  <div v-loading="busy" class="visual-review">
    <div class="review-stats">
      <div>
        <small>基线</small><strong>{{ baselines.length }}</strong>
      </div>
      <div>
        <small>待审变更</small><strong>{{ pending.length }}</strong>
      </div>
      <div>
        <small>已接收</small><strong>{{ accepted.length }}</strong>
      </div>
      <div class="review-hint muted">
        基线按「页面 + 视口 + 浏览器」分开存；接收一条变更 = 该页面的新基线就是本次实拍。
      </div>
    </div>

    <div class="section-toolbar">
      <h3 class="subheading">待审变更</h3>
      <el-button
        v-if="!readonly"
        type="primary"
        :disabled="!selected.length"
        @click="acceptSelected"
        >接收选中（{{ selected.length }}）</el-button
      >
    </div>
    <el-table
      :data="pending"
      size="small"
      empty-text="没有待审变更：所有页面与基线一致，或还没有跑过带视觉检查的任务"
      @selection-change="(rows: any[]) => (selected = rows)"
    >
      <el-table-column v-if="!readonly" type="selection" width="42" />
      <el-table-column label="页面" width="200">
        <template #default="{ row }">{{ pageOf(row) }}</template>
      </el-table-column>
      <el-table-column label="镜头" width="90">
        <template #default="{ row }">{{ shotOf(row) }}</template>
      </el-table-column>
      <el-table-column label="差异比例" width="110">
        <template #default="{ row }">{{ ratio(row.diff_ratio) }}</template>
      </el-table-column>
      <el-table-column prop="pixel_diff" label="差异像素" width="100" />
      <el-table-column prop="max_region_px" label="最大区域" width="100" />
      <el-table-column label="发现时间" width="180">
        <template #default="{ row }">{{ date(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="200">
        <template #default="{ row }">
          <el-button size="small" @click="openCompare(row)">三图对照</el-button>
          <el-button v-if="!readonly" size="small" type="primary" @click="acceptOne(row)"
            >接收</el-button
          >
        </template>
      </el-table-column>
    </el-table>

    <div class="section-toolbar">
      <h3 class="subheading">
        基线版本 <small class="muted">{{ baselines.length }} 条</small>
      </h3>
      <el-button @click="load">刷新</el-button>
    </div>
    <el-table
      :data="baselines"
      size="small"
      empty-text="还没有基线：跑一次带 OPEN_PAGE 的用例就会自动建立"
    >
      <el-table-column label="预览" width="120">
        <template #default="{ row }">
          <img
            v-if="baselineUrls[row.id]"
            :src="baselineUrls[row.id]"
            class="thumb"
            alt="基线缩略图"
            @click="openBaseline(row)"
          />
        </template>
      </el-table-column>
      <el-table-column prop="page_key" label="页面" width="200" />
      <el-table-column prop="shot_name" label="镜头" width="90" />
      <el-table-column prop="viewport" label="视口" width="100" />
      <el-table-column prop="browser" label="浏览器" width="100" />
      <el-table-column prop="version" label="版本" width="70" />
      <el-table-column label="尺寸" width="110">
        <template #default="{ row }">{{ row.width }}×{{ row.height }}</template>
      </el-table-column>
      <el-table-column label="建立时间" width="180">
        <template #default="{ row }">{{ date(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="100">
        <template #default="{ row }">
          <el-button size="small" text @click="openBaseline(row)"
            >查看</el-button
          >
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="compareOpen" title="三图对照" width="92%">
      <div v-if="compareRow" class="compare-grid">
        <figure>
          <img :src="compareUrls.baseline" alt="基线" />
          <figcaption>
            基线 {{ pageOf(compareRow) }} · 差异
            {{ ratio(compareRow.diff_ratio) }} · {{ compareRow.pixel_diff }} 像素
          </figcaption>
        </figure>
        <figure>
          <img :src="compareUrls.actual" alt="本次实拍" />
          <figcaption>本次实拍</figcaption>
        </figure>
        <figure>
          <img :src="compareUrls.diff" alt="差异图" />
          <figcaption>差异（红色为变化像素）</figcaption>
        </figure>
      </div>
      <details v-if="compareRow?.regions?.length" open>
        <summary>{{ compareRow.regions.length }} 处差异区域</summary>
        <pre class="detail-json">{{ JSON.stringify(compareRow.regions, null, 2) }}</pre>
      </details>
    </el-dialog>

    <el-dialog v-model="viewOpen" title="基线大图" width="92%">
      <img :src="viewUrl" alt="基线" style="width: 100%" />
    </el-dialog>
  </div>
</template>

<style scoped>
.visual-review {
  padding-top: 6px;
}
.review-stats {
  display: flex;
  gap: 22px;
  align-items: baseline;
  flex-wrap: wrap;
  padding: 12px 16px;
  border: 1px solid #e4dfec;
  border-radius: 10px;
  background: #fbfaff;
  margin-bottom: 12px;
}
.review-stats div {
  display: flex;
  flex-direction: column;
}
.review-stats small {
  color: #8a8199;
  font-size: 12px;
}
.review-stats strong {
  font-size: 20px;
}
.review-hint {
  flex: 1;
  min-width: 260px;
  font-size: 13px;
}
.thumb {
  width: 96px;
  height: 60px;
  object-fit: cover;
  object-position: top left;
  border: 1px solid #e4dfec;
  border-radius: 4px;
  cursor: zoom-in;
}
.compare-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.compare-grid figure {
  margin: 0;
}
.compare-grid img {
  width: 100%;
  border: 1px solid #e4dfec;
  border-radius: 6px;
  display: block;
}
.compare-grid figcaption {
  font-size: 12px;
  color: #8a8199;
  margin-top: 4px;
}
.detail-json {
  max-height: 220px;
  overflow: auto;
  font-size: 12px;
  background: #f7f5fb;
  padding: 8px;
  border-radius: 6px;
}
</style>
