<script setup lang="ts">
// Monitor.vue　管理员监控页。
// 自动化测试任务监控与系统日志管理按任务编号关联。TaskHistory 查询运行记录，环境池单独刷新以显示恢复进度。

import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, errorMessage } from "../api";
import TaskHistory from "../components/TaskHistory.vue";
import WorkspaceMaintenance from "../components/WorkspaceMaintenance.vue";

// pool 对应实际可租用的环境。任务数和空闲环境数不能直接换算，
// 两条任务可能指定同一环境。
const pool = ref<{ items: any[]; total: number; stuck: string[]; free: string[] }>({
  items: [],
  total: 0,
  stuck: [],
  free: [],
});
const loading = ref(false);
const repairing = ref("");
const taskView = ref<"active" | "attention" | "all">("active");

const badge = (status: string) =>
  ({ FREE: "success", LEASED: "warning", RESTORING: "info", BROKEN: "danger" })[status] || "info";

// computed 会在依赖的数据变化时重新计算，监控页刷新后无需再手动拼接异常提示。
const stuckText = computed(() =>
  pool.value.stuck.length
    ? `卡死 ${pool.value.stuck.length} 个：${pool.value.stuck.join("、")}`
    : "",
);

const localTime = (value?: string | null) =>
  value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";

// 执行任务 · 监控任务与环境占用
// 环境占用状态和任务列表分别刷新。任务结束后，环境可能仍处于恢复阶段。
async function load() {
  loading.value = true;
  try {
    pool.value = await api("get", "/environments");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    loading.value = false;
  }
}

// 修复针对具体环境，操作前应确认它确实异常，正常租用的环境不能随意重置。
async function repair(row: any) {
  try {
    // 修复会改变环境状态，先显示目标让管理员核对。取消确认时不应发送修复请求。
    await ElMessageBox.confirm(
      `将 ${row.code} 按快照 ${row.snapshot} 整库恢复，恢复期间它不能被任何任务使用。恢复是同步的，可能要十几秒。`,
      "恢复环境",
      { type: "warning", confirmButtonText: "开始恢复" },
    );
  } catch {
    return;
  }

  // 用正在修复的环境编号标记对应行，方便用户看出哪个环境正在处理。
  repairing.value = row.code;
  try {
    const result = await api("post", `/environments/${row.code}/repair`, {});
    ElMessage.success(
      result.restored
        ? `${row.code} 已恢复为 FREE（${result.restore_ms ?? "?"} ms）`
        : `${row.code} 本来就是 FREE，无需恢复`,
    );
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    repairing.value = "";
  }
}

onMounted(load);
</script>
<template>
  <div class="page-heading">
    <div>
      <span class="eyebrow">GLOBAL EXECUTION</span>
      <h1>全局任务监控<span class="title-dot">.</span></h1>
      <p>跨项目查看进度、异常与历史报告，并管理取消请求。</p>
    </div>
  </div>

  <section class="panel monitor-tasks" aria-label="全局任务">
    <div class="section-toolbar monitor-filters">
      <h2>任务</h2>
      <el-radio-group v-model="taskView" aria-label="任务范围">
        <el-radio-button value="active">排队与运行</el-radio-button>
        <el-radio-button value="attention">异常任务</el-radio-button>
        <el-radio-button value="all">全部记录</el-radio-button>
      </el-radio-group>
    </div>
    <TaskHistory source="monitor" :preset="taskView" />
  </section>

  <details class="panel monitor-environments">
    <summary>
      <strong>环境池</strong>
      <span class="muted">{{ pool.free.length }}/{{ pool.total }} 空闲</span>
      <el-tag v-if="pool.stuck.length" type="danger" size="small"
        >{{ pool.stuck.length }} 个待恢复</el-tag
      >
    </summary>
    <div class="section-toolbar monitor-environment-toolbar">
      <el-button :loading="loading" @click="load">刷新环境</el-button>
      <WorkspaceMaintenance @updated="load" />
    </div>
    <el-alert
      v-if="pool.stuck.length"
      type="error"
      :closable="false"
      show-icon
      :title="stuckText"
      description="可以使用对应环境的恢复操作。"
    />
    <el-table :data="pool.items" size="small" empty-text="环境池为空">
      <el-table-column prop="code" label="环境" width="150" />
      <el-table-column label="状态" width="110">
        <template #default="{ row }">
          <el-tag :type="badge(row.status)" effect="light">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="snapshot" label="快照" width="140" />
      <el-table-column label="租约" width="170">
        <template #default="{ row }">
          <span v-if="row.open_lease">
            任务 {{ row.open_lease.task_id ?? "—" }} · {{ row.open_lease.purpose }}
          </span>
          <span v-else class="muted">无</span>
        </template>
      </el-table-column>
      <el-table-column label="最近就绪" width="180">
        <template #default="{ row }">
          <span class="muted">{{ localTime(row.last_ready_at) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="地址">
        <template #default="{ row }">
          <code>{{ row.frontend_url }}</code>
          <span class="muted"> → </span><code>{{ row.backend_url }}</code>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="110" fixed="right">
        <template #default="{ row }">
          <el-button
            size="small"
            :type="row.stuck ? 'danger' : ''"
            :disabled="row.status === 'LEASED' || !!row.open_lease"
            :loading="repairing === row.code"
            @click="repair(row)"
          >
            恢复
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </details>
</template>

<style scoped>
.monitor-tasks,
.monitor-environments {
  min-height: 0;
}

.monitor-filters {
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.monitor-environments {
  margin-top: 18px;
  padding: 18px 24px;
}

.monitor-environments summary {
  cursor: pointer;
}

.monitor-environments summary > * {
  margin-left: 10px;
}

.monitor-environment-toolbar {
  justify-content: flex-end;
  margin: 12px 0;
}
</style>
