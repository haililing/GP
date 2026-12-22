<script setup lang="ts">
// SystemLogs.vue　系统日志查询。
// 按时间、来源和级别查找事件，再结合任务编号追溯具体执行过程。

import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, errorMessage } from "../api";
const rows = ref<any[]>([]),
  total = ref(0),
  page = ref(1),
  dates = ref<string[]>([]),
  busy = ref(false);
const filters = ref<Record<string, string>>({
  source: "",
  level: "",
  event: "",
  task_id: "",
  actor_id: "",
  request_id: "",
});
// 自动化测试任务监控与系统日志管理共用 task_id 追踪一次执行。排查单次接口调用时用 request_id 缩小范围。
async function load() {
  busy.value = true;
  try {
    const params = new URLSearchParams({ page: String(page.value) });
    Object.entries(filters.value).forEach(([k, v]) => {
      if (v) params.set(k, v);
    });
    if (dates.value?.length === 2) {
      params.set("created_from", new Date(dates.value[0]!).toISOString());
      params.set("created_to", new Date(dates.value[1]!).toISOString());
    }
    const data = await api("get", `/system-logs?${params}`);
    rows.value = data.items;
    total.value = data.total;
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
onMounted(load);
</script>
<template>
  <div class="page-heading">
    <div>
      <span class="eyebrow">SYSTEM ACTIVITY</span>
      <h1>系统日志<span class="title-dot">.</span></h1>
      <p>平台运行、API、Worker 事件与关键管理操作。按请求编号追踪问题。</p>
    </div>
  </div>
  <section class="panel" v-loading="busy">
    <div class="filter-grid">
      <el-select v-model="filters.source" clearable placeholder="来源"
        ><el-option
          v-for="s in ['API', 'PLATFORM', 'WORKER', 'AUDIT']"
          :key="s"
          :value="s"
          :label="s"
      /></el-select>
      <el-select v-model="filters.level" clearable placeholder="级别"
        ><el-option
          v-for="s in ['INFO', 'WARNING', 'ERROR']"
          :key="s"
          :value="s"
          :label="s"
      /></el-select>
      <el-input
        v-model="filters.event"
        placeholder="事件（精确匹配）"
        clearable
      /><el-input
        v-model="filters.task_id"
        placeholder="任务ID"
        clearable
      /><el-input
        v-model="filters.actor_id"
        placeholder="操作者ID"
        clearable
      /><el-input
        v-model="filters.request_id"
        placeholder="请求编号"
        clearable
      />
      <el-date-picker
        v-model="dates"
        type="datetimerange"
        start-placeholder="开始时间"
        end-placeholder="结束时间"
      />
      <el-button
        type="primary"
        @click="
          page = 1;
          load();
        "
        >查询日志</el-button
      >
    </div>
    <el-table :data="rows" empty-text="没有匹配的系统日志"
      ><el-table-column type="expand"
        ><template #default="{ row }">
          <pre>{{ JSON.stringify(row.details, null, 2) }}</pre>
          <p>
            请求：{{ row.request_id || "—" }} · 操作者：{{
              row.actor_id || "—"
            }}
          </p></template
        ></el-table-column
      ><el-table-column label="时间" min-width="170"
        ><template #default="{ row }">{{
          new Date(row.created_at).toLocaleString()
        }}</template></el-table-column
      ><el-table-column
        prop="source"
        label="来源"
        width="100" /><el-table-column
        prop="level"
        label="级别"
        width="100" /><el-table-column
        prop="event"
        label="事件"
        min-width="200" /><el-table-column
        prop="message"
        label="说明"
        min-width="260" /><el-table-column
        prop="task_id"
        label="任务"
        width="80"
    /></el-table>
    <el-pagination
      v-model:current-page="page"
      :page-size="20"
      :total="total"
      layout="prev,pager,next,total"
      @current-change="load"
    />
  </section>
</template>
