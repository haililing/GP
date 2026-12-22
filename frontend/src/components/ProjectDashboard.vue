<script setup lang="ts">
// ProjectDashboard.vue　项目质量看板。
// 把后端统计结果转换成趋势、维度对比和需求覆盖等图表。

import { computed, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api, errorMessage } from "../api";
import { showSecondaryProjectTools } from "../uiState";

const props = defineProps<{ projectId: number }>();
const data = ref<any>(null);
const busy = ref(false);

const DIMENSIONS = ["FUNCTIONAL", "VISUAL", "LAYOUT", "A11Y", "PERF", "RUNTIME"];
const NAMES: Record<string, string> = {
  FUNCTIONAL: "功能",
  VISUAL: "视觉",
  LAYOUT: "布局",
  A11Y: "可访问",
  PERF: "性能",
  RUNTIME: "运行时",
};

const runs = computed(() => data.value?.runs || { total: 0, gate: {}, cases: {} });
const findings = computed(() => data.value?.findings || { by_dimension: {}, new: 0, fixed: 0 });
const scores = computed<Record<string, number | null>>(() => data.value?.scores || {});
const trend = computed<any[]>(() => data.value?.trend || []);
const coverage = computed(() => data.value?.coverage || { pages: {}, elements: {} });
const defectBlock = computed(() => data.value?.defects || { by_status: {}, trend: [] });
const stabilityBlock = computed(
  () => data.value?.stability || { by_status: {}, trend: [] },
);
const DEFECT_STATE: Record<string, string> = {
  NEW: "待确认",
  CONFIRMED: "已确认",
  FIXING: "修复中",
  FIXED: "待验证",
  VERIFIED: "已验证",
  CLOSED: "已关闭",
  REJECTED: "已驳回",
};
const DEFECT_ORDER = ["NEW", "CONFIRMED", "FIXING", "FIXED", "VERIFIED", "CLOSED", "REJECTED"];
const defectStates = computed(() =>
  DEFECT_ORDER.map((key) => ({
    key,
    label: DEFECT_STATE[key],
    count: defectBlock.value.by_status?.[key] || 0,
  })),
);

// 统计前先看分母，无执行记录与执行后没有通过是不同情况。
const passRate = computed(() => {
  const rate = runs.value.cases?.pass_rate;
  return rate === null || rate === undefined ? "—" : `${(rate * 100).toFixed(1)}%`;
});

/** 雷达：每个维度一个顶点，半径按 0–100 分缩放。没有数据的维度按 0 画，但标签写 —。 */
// 不同维度统一映射到雷达图，查看差异时要结合该维度实际采集的样本。
const radar = computed(() => {
  const size = 260,
    center = size / 2,
    radius = center - 42;
  const points = DIMENSIONS.map((name, index) => {
    const angle = (Math.PI * 2 * index) / DIMENSIONS.length - Math.PI / 2;
    const score = scores.value[name];
    const ratio = score === null || score === undefined ? 0 : Math.max(0, Math.min(100, score)) / 100;
    return {
      name,
      label: NAMES[name],
      score,
      x: center + Math.cos(angle) * radius * ratio,
      y: center + Math.sin(angle) * radius * ratio,
      ax: center + Math.cos(angle) * radius,
      ay: center + Math.sin(angle) * radius,
      tx: center + Math.cos(angle) * (radius + 20),
      ty: center + Math.sin(angle) * (radius + 20),
    };
  });
  return {
    size,
    center,
    radius,
    points,
    polygon: points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" "),
    axes: points.map((p) => ({ x: p.ax, y: p.ay })),
    rings: [0.25, 0.5, 0.75, 1].map((ratio) =>
      points
        .map(
          (p) =>
            `${(center + (p.ax - center) * ratio).toFixed(1)},${(center + (p.ay - center) * ratio).toFixed(1)}`,
        )
        .join(" "),
    ),
  };
});

/** 通用折线：任意条序列，按窗口内最大值归一。三处图共用一套算法。 */
function lineChart(rows: any[], keys: string[]) {
  const width = 640,
    height = 180,
    pad = 28;
  if (!rows.length) return null;
  const max = Math.max(1, ...rows.flatMap((r) => keys.map((k) => Number(r[k]) || 0)));
  const step = rows.length > 1 ? (width - pad * 2) / (rows.length - 1) : 0;
  const y = (value: number) => height - pad - (value / max) * (height - pad * 2);
  return {
    width,
    height,
    pad,
    max,
    lines: keys.map((key) => ({
      key,
      points: rows
        .map((row, index) => `${(pad + index * step).toFixed(1)},${y(Number(row[key]) || 0).toFixed(1)}`)
        .join(" "),
      // 单日数据时折线画不出东西，靠这些点把数值显示出来
      dots: rows.map((row, index) => ({
        x: pad + index * step,
        y: y(Number(row[key]) || 0),
        value: Number(row[key]) || 0,
      })),
    })),
    labels: rows.map((row, index) => ({
      x: pad + index * step,
      date: String(row.date).slice(5),
      show: rows.length <= 8 || index % Math.ceil(rows.length / 8) === 0,
    })),
  };
}

const chart = computed(() => lineChart(trend.value, ["new", "fixed"]));
const defectChart = computed(() => lineChart(defectBlock.value.trend || [], ["created", "verified"]));
const stabilityChart = computed(() =>
  lineChart(stabilityBlock.value.trend || [], ["done", "failed"]),
);

const dimensionRows = computed(() =>
  DIMENSIONS.map((name) => {
    const bucket = findings.value.by_dimension?.[name] || {};
    return {
      name,
      label: NAMES[name],
      new: bucket.NEW || 0,
      existing: bucket.EXISTING || 0,
      fixed: bucket.FIXED || 0,
    };
  }),
);

const maxDimension = computed(() =>
  Math.max(1, ...dimensionRows.value.map((row) => row.new + row.existing)),
);

// 切换项目后需要重新请求对应项目的统计，不能沿用上个项目的图表。
async function load() {
  busy.value = true;
  try {
    data.value = await api("get", `/projects/${props.projectId}/dashboard?days=30`);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}

function barWidth(value: number) {
  return `${Math.round((value / maxDimension.value) * 100)}%`;
}

watch(() => props.projectId, load);
onMounted(load);
</script>

<template>
  <div v-loading="busy" class="dashboard">
    <template v-if="data">
      <div class="kpi-row">
        <div class="kpi">
          <small>近 30 天运行</small><strong>{{ runs.total }}</strong>
        </div>
        <div class="kpi">
          <small>用例通过率</small><strong>{{ passRate }}</strong>
        </div>
        <div class="kpi">
          <small>新增发现</small><strong>{{ findings.new }}</strong>
        </div>
        <div class="kpi">
          <small>已修复</small><strong>{{ findings.fixed }}</strong>
        </div>
        <div class="kpi gate">
          <small>质量门禁</small>
          <span>
            <el-tag type="success" size="small">PASS {{ runs.gate.PASS || 0 }}</el-tag>
            <el-tag type="warning" size="small">WARN {{ runs.gate.WARN || 0 }}</el-tag>
            <el-tag type="danger" size="small">FAIL {{ runs.gate.FAIL || 0 }}</el-tag>
          </span>
        </div>
      </div>

      <div class="grid">
        <section class="panel-card">
          <h3>维度干净率</h3>
          <p class="muted small">
            该维度有多少比例的运行没有新增问题；功能维度用的是用例通过率。
          </p>
          <svg :viewBox="`0 0 ${radar.size} ${radar.size}`" class="radar" role="img" aria-label="维度雷达图">
            <polygon
              v-for="(ring, index) in radar.rings"
              :key="index"
              :points="ring"
              fill="none"
              stroke="#e6e0f0"
              stroke-width="1"
            />
            <line
              v-for="(axis, index) in radar.axes"
              :key="`axis-${index}`"
              :x1="radar.center"
              :y1="radar.center"
              :x2="axis.x"
              :y2="axis.y"
              stroke="#eee8f6"
            />
            <polygon :points="radar.polygon" fill="rgba(124,92,214,0.25)" stroke="#7c5cd6" stroke-width="2" />
            <text
              v-for="point in radar.points"
              :key="`label-${point.name}`"
              :x="point.tx"
              :y="point.ty"
              text-anchor="middle"
              dominant-baseline="middle"
              class="axis-label"
            >
              {{ point.label }}
              <tspan class="axis-score">{{ point.score === null ? "—" : point.score }}</tspan>
            </text>
          </svg>
        </section>

        <section class="panel-card">
          <h3>发现趋势</h3>
          <p class="muted small">每天新增与修复的条数（三态模型给出的结论）。</p>
          <svg v-if="chart" :viewBox="`0 0 ${chart.width} ${chart.height}`" class="trend" role="img" aria-label="发现趋势">
            <line :x1="chart.pad" :y1="chart.height - chart.pad" :x2="chart.width - chart.pad" :y2="chart.height - chart.pad" stroke="#e6e0f0" />
            <line :x1="chart.pad" :y1="chart.pad" :x2="chart.width - chart.pad" :y2="chart.pad" stroke="#f2edf8" />
            <polyline
              v-for="(line, index) in chart.lines"
              :key="line.key"
              :points="line.points"
              fill="none"
              :stroke="index === 0 ? '#cf6675' : '#57a88a'"
              stroke-width="2"
            />
            <circle
              v-for="(dot, dotIndex) in chart.lines.flatMap((l) => l.dots)"
              :key="'d' + dotIndex"
              :cx="dot.x"
              :cy="dot.y"
              r="3"
              fill="#fff"
              stroke="#cf6675"
              stroke-width="2"
            />
            <g v-for="(label, index) in chart.labels" :key="index">
              <text v-if="label.show" :x="label.x" :y="chart.height - 8" text-anchor="middle" class="axis-label">
                {{ label.date }}
              </text>
            </g>
          </svg>
          <p v-else class="muted">窗口内还没有数据。</p>
          <div class="legend">
            <span><i class="dot new"></i>新增</span><span><i class="dot fixed"></i>已修复</span>
            <span class="muted">纵轴上界 {{ chart?.max || 0 }}</span>
          </div>
        </section>
      </div>

      <div class="grid">
        <section class="panel-card">
          <h3>按维度</h3>
          <div v-for="row in dimensionRows" :key="row.name" class="dim-row">
            <span class="dim-name">{{ row.label }}</span>
            <div class="dim-bar">
              <span class="bar-new" :style="{ width: barWidth(row.new) }" :title="`新增 ${row.new}`"></span>
              <span class="bar-old" :style="{ width: barWidth(row.existing) }" :title="`存量 ${row.existing}`"></span>
            </div>
            <span class="dim-count">{{ row.new }} / {{ row.existing }}</span>
          </div>
          <div class="legend">
            <span><i class="dot new"></i>新增</span><span><i class="dot old"></i>存量</span>
          </div>
        </section>

        <section class="panel-card">
          <h3>覆盖</h3>
          <div class="cover-row">
            <span>页面</span>
            <div class="cover-bar"><span :style="{ width: coverage.pages.total ? `${(coverage.pages.covered / coverage.pages.total) * 100}%` : '0%' }"></span></div>
            <span class="dim-count">{{ coverage.pages.covered }} / {{ coverage.pages.total }}</span>
          </div>
          <div class="cover-row">
            <span>元素</span>
            <div class="cover-bar"><span :style="{ width: coverage.elements.total ? `${(coverage.elements.covered / coverage.elements.total) * 100}%` : '0%' }"></span></div>
            <span class="dim-count">{{ coverage.elements.covered }} / {{ coverage.elements.total }}</span>
          </div>
          <p class="muted small">
            页面覆盖 = 有用例用 OPEN_PAGE 打开的页面；元素覆盖 = 被任一步骤引用的元素。
          </p>
        </section>
      </div>

      <div class="grid">
        <section class="panel-card">
          <h3>缺陷趋势</h3>
          <div class="mini-kpi">
            <div><small>未关闭</small><strong>{{ defectBlock.open || 0 }}</strong></div>
            <div><small>累计</small><strong>{{ defectBlock.total || 0 }}</strong></div>
            <div>
              <small>中位闭环</small>
              <strong>{{ defectBlock.median_verify_hours == null ? "—" : defectBlock.median_verify_hours + "h" }}</strong>
            </div>
          </div>
          <svg
            v-if="defectChart"
            :viewBox="`0 0 ${defectChart.width} ${defectChart.height}`"
            class="trend"
            role="img"
            aria-label="缺陷趋势"
          >
            <line :x1="defectChart.pad" :y1="defectChart.height - defectChart.pad" :x2="defectChart.width - defectChart.pad" :y2="defectChart.height - defectChart.pad" stroke="#e6e0f0" />
            <polyline
              v-for="(line, index) in defectChart.lines"
              :key="line.key"
              :points="line.points"
              fill="none"
              :stroke="index === 0 ? '#7c5cd6' : '#57a88a'"
              stroke-width="2"
            />
            <circle
              v-for="(dot, dotIndex) in defectChart.lines.flatMap((l) => l.dots)"
              :key="'dd' + dotIndex"
              :cx="dot.x"
              :cy="dot.y"
              r="3"
              fill="#fff"
              stroke="#7c5cd6"
              stroke-width="2"
            />
            <g v-for="(label, index) in defectChart.labels" :key="index">
              <text v-if="label.show" :x="label.x" :y="defectChart.height - 8" text-anchor="middle" class="axis-label">
                {{ label.date }}
              </text>
            </g>
          </svg>
          <p v-else class="muted small">窗口内还没有缺陷。</p>
          <div class="legend">
            <span><i class="dot def"></i>立项</span><span><i class="dot fixed"></i>已验证</span>
          </div>
          <div class="state-row">
            <span v-for="item in defectStates" :key="item.key" class="state-chip">
              {{ item.label }} {{ item.count }}
            </span>
          </div>
        </section>

        <section v-if="showSecondaryProjectTools" class="panel-card">
          <h3>回归稳定性</h3>
          <div class="mini-kpi">
            <div>
              <small>连续通过</small>
              <strong>{{ stabilityBlock.current_streak || 0 }} 轮</strong>
            </div>
            <div>
              <small>通过率</small>
              <strong>{{
                stabilityBlock.pass_rate == null ? "—" : (stabilityBlock.pass_rate * 100).toFixed(1) + "%"
              }}</strong>
            </div>
            <div>
              <small>单轮均耗时</small>
              <strong>{{
                stabilityBlock.avg_duration_ms == null
                  ? "—"
                  : (stabilityBlock.avg_duration_ms / 1000).toFixed(1) + "s"
              }}</strong>
            </div>
          </div>
          <p class="muted small">
            重叠次数 <b :class="stabilityBlock.overlaps ? 'bad' : 'good'">{{ stabilityBlock.overlaps ?? 0 }}</b>
            ——这套调度按设计应为 0；一旦不是 0，就说明互斥那一层出了问题。
          </p>
          <svg
            v-if="stabilityChart"
            :viewBox="`0 0 ${stabilityChart.width} ${stabilityChart.height}`"
            class="trend"
            role="img"
            aria-label="回归轮次"
          >
            <line :x1="stabilityChart.pad" :y1="stabilityChart.height - stabilityChart.pad" :x2="stabilityChart.width - stabilityChart.pad" :y2="stabilityChart.height - stabilityChart.pad" stroke="#e6e0f0" />
            <polyline
              v-for="(line, index) in stabilityChart.lines"
              :key="line.key"
              :points="line.points"
              fill="none"
              :stroke="index === 0 ? '#57a88a' : '#cf6675'"
              stroke-width="2"
            />
            <circle
              v-for="(dot, dotIndex) in stabilityChart.lines.flatMap((l) => l.dots)"
              :key="'sd' + dotIndex"
              :cx="dot.x"
              :cy="dot.y"
              r="3"
              fill="#fff"
              stroke="#57a88a"
              stroke-width="2"
            />
            <g v-for="(label, index) in stabilityChart.labels" :key="index">
              <text v-if="label.show" :x="label.x" :y="stabilityChart.height - 8" text-anchor="middle" class="axis-label">
                {{ label.date }}
              </text>
            </g>
          </svg>
          <p v-else class="muted small">窗口内还没有定时回归轮次。</p>
          <div class="legend">
            <span><i class="dot done"></i>完成</span><span><i class="dot new"></i>失败</span>
            <span class="muted">共 {{ stabilityBlock.runs || 0 }} 轮</span>
          </div>
        </section>
      </div>
    </template>
    <el-empty v-else-if="!busy" description="还没有可聚合的运行数据" />
  </div>
</template>

<style scoped>
.dashboard {
  padding-top: 6px;
}
.kpi-row {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.kpi {
  flex: 1;
  min-width: 150px;
  border: 1px solid #e4dfec;
  border-radius: 10px;
  background: #fbfaff;
  padding: 12px 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.kpi small {
  color: #8a8199;
  font-size: 12px;
}
.kpi strong {
  font-size: 22px;
}
.kpi.gate span {
  display: flex;
  gap: 6px;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 14px;
  margin-bottom: 14px;
}
.panel-card {
  border: 1px solid #e4dfec;
  border-radius: 10px;
  padding: 14px 16px;
  background: #fff;
}
.panel-card h3 {
  margin: 0 0 4px;
  font-size: 15px;
}
.small {
  font-size: 12px;
}
.radar,
.trend {
  width: 100%;
  height: auto;
  margin-top: 6px;
}
.axis-label {
  font-size: 11px;
  fill: #7a7089;
}
.axis-score {
  font-weight: 600;
  fill: #4b4159;
}
.legend {
  display: flex;
  gap: 14px;
  font-size: 12px;
  color: #6a6277;
  margin-top: 6px;
  align-items: center;
}
.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-right: 5px;
}
.dot.new {
  background: #cf6675;
}
.dot.fixed {
  background: #57a88a;
}
.dot.old {
  background: #c9c1d8;
}
.dot.def {
  background: #7c5cd6;
}
.dot.done {
  background: #57a88a;
}
.mini-kpi {
  display: flex;
  gap: 18px;
  margin: 6px 0 4px;
}
.mini-kpi div {
  display: flex;
  flex-direction: column;
}
.mini-kpi small {
  color: #8a8199;
  font-size: 11px;
}
.mini-kpi strong {
  font-size: 18px;
  font-variant-numeric: tabular-nums;
}
.state-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.state-chip {
  font-size: 11px;
  color: #5c536b;
  background: #f5f1fb;
  border-radius: 10px;
  padding: 2px 8px;
}
.good {
  color: #2f8f6d;
}
.bad {
  color: #cf6675;
}
.dim-row,
.cover-row {
  display: grid;
  grid-template-columns: 64px 1fr 76px;
  align-items: center;
  gap: 10px;
  margin: 8px 0;
  font-size: 13px;
}
.dim-bar {
  display: flex;
  height: 14px;
  background: #f3eefb;
  border-radius: 7px;
  overflow: hidden;
}
.bar-new {
  background: #cf6675;
}
.bar-old {
  background: #c9c1d8;
}
.dim-count {
  text-align: right;
  color: #6a6277;
  font-variant-numeric: tabular-nums;
}
.cover-bar {
  height: 14px;
  background: #f3eefb;
  border-radius: 7px;
  overflow: hidden;
}
.cover-bar span {
  display: block;
  height: 100%;
  background: #7c5cd6;
}
</style>
