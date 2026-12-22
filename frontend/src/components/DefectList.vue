<script setup lang="ts">
// DefectList.vue　缺陷列表。
// 将质量发现转为可以处理和跟踪的工作项，显示状态及允许的操作。

import { computed, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, errorMessage } from "../api";

const props = defineProps<{ projectId: number; readonly?: boolean }>();
const rows = ref<any[]>([]);
const busy = ref(false);
const status = ref("");

const DIMENSIONS: Record<string, string> = {
  FUNCTIONAL: "功能",
  VISUAL: "视觉",
  LAYOUT: "布局",
  A11Y: "可访问",
  PERF: "性能",
  RUNTIME: "运行时",
};
const STATUS_NAME: Record<string, string> = {
  NEW: "待确认",
  CONFIRMED: "已确认",
  FIXING: "修复中",
  FIXED: "待验证",
  VERIFIED: "已验证",
  CLOSED: "已关闭",
  REJECTED: "已驳回",
};
// 与后端 platform_app/defects.py 的 TRANSITIONS 保持一致
// 不同阶段允许的下一步不同，页面据此决定哪些操作可选。
const TRANSITIONS: Record<string, string[]> = {
  NEW: ["CONFIRMED", "REJECTED"],
  CONFIRMED: ["FIXING", "REJECTED"],
  FIXING: ["FIXED", "REJECTED"],
  FIXED: ["VERIFIED", "FIXING", "REJECTED"],
  VERIFIED: ["CLOSED", "FIXING"],
  CLOSED: [],
  REJECTED: [],
};
const ACTION_NAME: Record<string, string> = {
  CONFIRMED: "确认",
  FIXING: "开始修",
  FIXED: "标记已修",
  VERIFIED: "手动验证",
  CLOSED: "关闭",
  REJECTED: "驳回",
};
const tone: Record<string, string> = {
  NEW: "info",
  CONFIRMED: "warning",
  FIXING: "warning",
  FIXED: "primary",
  VERIFIED: "success",
  CLOSED: "info",
  REJECTED: "danger",
};
const BLOCKER_TONE: Record<string, string> = {
  BLOCKER: "danger",
  MAJOR: "warning",
  MINOR: "info",
  INFO: "info",
};

const counts = computed(() => {
  const bucket: Record<string, number> = {};
  rows.value.forEach((row) => (bucket[row.status] = (bucket[row.status] || 0) + 1));
  return bucket;
});
const open = computed(
  () => (counts.value.NEW || 0) + (counts.value.CONFIRMED || 0) + (counts.value.FIXING || 0),
);

async function load() {
  busy.value = true;
  try {
    const params = new URLSearchParams({ page_size: "100" });
    if (status.value) params.set("status", status.value);
    const page = await api("get", `/projects/${props.projectId}/defects?${params}`);
    rows.value = page.items || [];
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}

// 发送状态变更后再更新显示，避免把尚未成功的操作当成已完成。
async function move(row: any, next: string) {
  if (next === "REJECTED" || next === "CLOSED") {
    try {
      await ElMessageBox.confirm(
        `把 ${row.code} 标记为「${STATUS_NAME[next]}」？`,
        STATUS_NAME[next],
        { type: "warning", confirmButtonText: "确定", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
  }
  try {
    await api("patch", `/defects/${row.id}`, { status: next });
    ElMessage.success(`${row.code} → ${STATUS_NAME[next]}`);
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

function date(value: string | null) {
  return value ? value.replace("T", " ").slice(0, 19) : "—";
}

watch(() => props.projectId, load);
watch(status, load);
onMounted(load);
</script>

<template>
  <section class="defect-list" v-loading="busy">
    <div class="head">
      <div>
        <h3>缺陷工单</h3>
        <p class="muted small">
          立项后带着发现指纹走。开发者把状态改到「待验证」，下一次跑完且该问题不再出现，平台自动置为「已验证」。
        </p>
      </div>
      <div class="head-actions">
        <span class="muted small">未关闭 {{ open }}</span>
        <el-select v-model="status" placeholder="全部状态" clearable style="width: 140px">
          <el-option
            v-for="(label, key) in STATUS_NAME"
            :key="key"
            :label="label"
            :value="key"
          />
        </el-select>
        <el-button text @click="load">刷新</el-button>
      </div>
    </div>

    <el-table :data="rows" empty-text="还没有缺陷。到运行报告的发现行点「提缺陷」即可立项。">
      <el-table-column prop="code" label="编号" width="100" />
      <el-table-column prop="title" label="标题" show-overflow-tooltip />
      <el-table-column label="维度" width="90">
        <template #default="{ row }">{{ DIMENSIONS[row.dimension] || row.dimension }}</template>
      </el-table-column>
      <el-table-column label="严重级" width="90">
        <template #default="{ row }">
          <el-tag size="small" :type="BLOCKER_TONE[row.severity]">{{ row.severity }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="96">
        <template #default="{ row }">
          <el-tag size="small" :type="tone[row.status]">{{ STATUS_NAME[row.status] }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="验证" width="150">
        <template #default="{ row }">
          <span v-if="row.verified_task_id" class="muted small">
            任务 #{{ row.verified_task_id }} · {{ date(row.verified_at) }}
          </span>
          <span v-else class="muted small">—</span>
        </template>
      </el-table-column>
      <el-table-column label="创建" width="150">
        <template #default="{ row }">
          <span class="muted small">{{ date(row.created_at) }}</span>
        </template>
      </el-table-column>
      <el-table-column v-if="!readonly" label="流转" width="230">
        <template #default="{ row }">
          <el-button
            v-for="next in TRANSITIONS[row.status]"
            :key="next"
            text
            size="small"
            @click="move(row, next)"
            >{{ ACTION_NAME[next] }}</el-button
          >
        </template>
      </el-table-column>
    </el-table>
  </section>
</template>

<style scoped>
.defect-list {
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
  align-items: center;
  gap: 10px;
}
.small {
  font-size: 12px;
}
</style>
