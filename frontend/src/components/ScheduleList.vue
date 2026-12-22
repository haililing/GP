<script setup lang="ts">
// ScheduleList.vue　定时回归配置。
// 用户安排运行周期和用例，调度服务到期后发起任务。

import { computed, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, errorMessage } from "../api";

const props = defineProps<{ projectId: number; cases: any[] }>();
const rows = ref<any[]>([]);
const busy = ref(false);
const dialog = ref(false);
const saving = ref(false);
const form = ref({
  name: "定时全量回归",
  case_ids: [] as number[],
  interval_value: 30,
  unit: 60 as number,
  enabled: true,
});

const UNITS = [
  { label: "秒", value: 1 },
  { label: "分钟", value: 60 },
  { label: "小时", value: 3600 },
  { label: "天", value: 86400 },
];

// 把界面选择的时间单位换算成统一的秒数，供后端计算下次触发时间。
const intervalSeconds = computed(() => Math.max(1, Math.round(form.value.interval_value * form.value.unit)));

const enabledCases = computed(() => (props.cases || []).filter((row) => row.enabled));

async function load() {
  busy.value = true;
  try {
    const page = await api("get", `/projects/${props.projectId}/schedules`);
    rows.value = page.items || [];
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}

function openDialog() {
  form.value = {
    name: "定时全量回归",
    case_ids: enabledCases.value.map((row) => row.id),
    interval_value: 30,
    unit: 60,
    enabled: true,
  };
  dialog.value = true;
}

async function save() {
  if (!form.value.case_ids.length) return ElMessage.warning("至少选一条用例");
  if (intervalSeconds.value < 10) return ElMessage.warning("间隔不能小于 10 秒");
  saving.value = true;
  try {
    await api("post", `/projects/${props.projectId}/schedules`, {
      name: form.value.name,
      case_ids: form.value.case_ids,
      interval_seconds: intervalSeconds.value,
      enabled: form.value.enabled,
      viewports: ["1440x900"],
    });
    ElMessage.success("已创建");
    dialog.value = false;
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    saving.value = false;
  }
}

async function toggle(row: any) {
  try {
    await api("patch", `/schedules/${row.id}`, { enabled: !row.enabled });
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

// 手动触发一次计划，查看执行结果仍使用普通任务详情。
async function runNow(row: any) {
  try {
    const result = await api("post", `/schedules/${row.id}/run-now`, {});
    ElMessage.success(`已排队，任务 #${result.task_id}`);
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

async function remove(row: any) {
  try {
    await ElMessageBox.confirm(`删除计划「${row.name}」？已排队的那一轮不受影响。`, "删除", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await api("delete", `/schedules/${row.id}`);
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

function humanInterval(seconds: number) {
  if (seconds % 86400 === 0) return `每 ${seconds / 86400} 天`;
  if (seconds % 3600 === 0) return `每 ${seconds / 3600} 小时`;
  if (seconds % 60 === 0) return `每 ${seconds / 60} 分钟`;
  return `每 ${seconds} 秒`;
}

function time(value: string | null) {
  return value ? value.replace("T", " ").slice(0, 19) : "—";
}

watch(() => props.projectId, load);
onMounted(load);
</script>

<template>
  <section class="schedule-list" v-loading="busy">
    <div class="head">
      <div>
        <h3>定时回归</h3>
        <p class="muted small">
          间隔可以是任意秒数（演示用 20 秒也行）。上一轮没结束就不会开第二轮；
          单轮比间隔还慢时会连着跑，不会排队堆积。
        </p>
      </div>
      <div class="head-actions">
        <el-button text @click="load">刷新</el-button>
        <el-button type="primary" @click="openDialog">新建计划</el-button>
      </div>
    </div>

    <el-table :data="rows" empty-text="还没有计划。新建一个，或者先手动点「立即执行」看看效果。">
      <el-table-column prop="name" label="计划" show-overflow-tooltip />
      <el-table-column label="间隔" width="110">
        <template #default="{ row }">{{ humanInterval(row.interval_seconds) }}</template>
      </el-table-column>
      <el-table-column label="用例" width="80">
        <template #default="{ row }">{{ (row.case_ids || []).length }}</template>
      </el-table-column>
      <el-table-column label="下次运行" width="170">
        <template #default="{ row }">
          <span class="muted small">{{ row.enabled ? time(row.next_run_at) : "已停用" }}</span>
        </template>
      </el-table-column>
      <el-table-column label="当前状态" width="200">
        <template #default="{ row }">
          <el-tag v-if="row.running" type="warning" size="small">跑着 #{{ row.running.task_id }}</el-tag>
          <span v-else-if="row.last_status" class="muted small">
            上一轮 #{{ row.last_task_id }} · {{ row.last_status }}
          </span>
          <span v-else class="muted small">还没跑过</span>
        </template>
      </el-table-column>
      <el-table-column label="跳过" width="70">
        <template #default="{ row }">
          <span class="muted small">{{ row.skipped_count }}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="240">
        <template #default="{ row }">
          <el-button
            text
            size="small"
            :disabled="!!row.running"
            @click="runNow(row)"
            >立即执行</el-button
          >
          <el-button text size="small" @click="toggle(row)">{{ row.enabled ? "停用" : "启用" }}</el-button>
          <el-button text size="small" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialog" title="新建定时回归" width="520px">
      <el-form label-width="88px">
        <el-form-item label="名称">
          <el-input v-model="form.name" maxlength="120" />
        </el-form-item>
        <el-form-item label="用例">
          <el-select v-model="form.case_ids" multiple filterable style="width: 100%">
            <el-option
              v-for="item in enabledCases"
              :key="item.id"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="间隔">
          <div class="interval-row">
            <el-input-number v-model="form.interval_value" :min="1" :max="999" controls-position="right" />
            <el-select v-model="form.unit" style="width: 100px">
              <el-option v-for="unit in UNITS" :key="unit.value" :label="unit.label" :value="unit.value" />
            </el-select>
            <span class="muted small">= {{ intervalSeconds }} 秒</span>
          </div>
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">创建</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.schedule-list {
  padding-top: 6px;
}
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 10px;
}
.head h3 {
  margin: 0 0 4px;
  font-size: 15px;
}
.head-actions {
  display: flex;
  gap: 8px;
}
.interval-row {
  display: flex;
  align-items: center;
  gap: 10px;
}
.small {
  font-size: 12px;
}
</style>
