<script setup lang="ts">
// RequirementMatrix.vue　需求覆盖矩阵。
// 展示每条需求关联了哪些用例、是否执行以及最近一次的验证情况。

import { computed, onMounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { all, api, errorMessage } from "../api";

/**
 * 需求覆盖矩阵：行是"被测系统该验什么"，列只看域。
 *
 * 三个口径分开报，是因为它们回答的是三个不同的问题，混成一个数就没法追责：
 *   需求覆盖 = 有没有用例认领这条需求（没认领 = 这条需求没人管）
 *   执行覆盖 = 认领的用例跑过没有（跑过但没过 ≠ 没跑）
 *   通过覆盖 = 最近一次跑是不是通过（历史通过过、现在挂了 = 现状是失败）
 *
 * 表格状态取"每条需求下所有启用用例的最近一次结果"，聚合规则在后端
 * platform_app/requirements.py：任一失败即失败，任一未跑即未跑，全通过才通过。
 */
const props = defineProps<{ projectId: number; canEdit: boolean }>();

const matrix = ref<any>(null);
const cases = ref<any[]>([]);
const busy = ref(false);
const saving = ref(false);

const dialog = ref(false);
const editing = ref<any>(null);
const blank = {
  code: "",
  domain: "",
  title: "",
  priority: "P1",
  role: "",
  precondition: "",
  action: "",
  expect_ui: "",
  expect_code: "",
  expect_db: "",
  enabled: true,
};
const form = reactive({ ...blank });

const bindDialog = ref(false);
const binding = ref<any>(null);
const picked = ref<number[]>([]);
const keyword = ref("");

const items = computed<any[]>(() => matrix.value?.items || []);
const summary = computed<any>(() => matrix.value?.summary || null);
// 搜索只缩小弹窗内的候选范围，已经选中的关联仍需单独保存。
const filteredCases = computed(() => {
  const text = keyword.value.trim().toLowerCase();
  if (!text) return cases.value;
  return cases.value.filter((row) => row.name.toLowerCase().includes(text));
});

const STATUS: Record<string, { label: string; tone: string; hint: string }> = {
  PASS: { label: "通过", tone: "success", hint: "最近一次执行通过" },
  FAIL: { label: "失败", tone: "danger", hint: "最近一次执行失败或中断" },
  NOT_RUN: { label: "未执行", tone: "warning", hint: "已关联用例，还没有完整的执行记录" },
  UNTESTED: { label: "未关联", tone: "info", hint: "没有任何启用的用例认领这条需求" },
};

function tone(status: string) {
  return STATUS[status]?.tone || "info";
}
function label(status: string) {
  return STATUS[status]?.label || status;
}
function hint(status: string) {
  return STATUS[status]?.hint || "";
}
// 有用例关联、跑过用例和最近通过是三个不同的统计口径。
function coverage(cov: any) {
  if (!cov || !cov.total) return "—";
  return `${cov.covered} / ${cov.total}`;
}
function percent(cov: any) {
  if (!cov || !cov.total) return 0;
  return Math.round((cov.covered / cov.total) * 100);
}
function when(value: string | null) {
  return value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
}
function caseNames(row: any) {
  return (row.cases || []).map((item: any) => item.name).join("、") || "尚未关联用例";
}

async function load() {
  busy.value = true;
  try {
    const [data, list] = await Promise.all([
      api("get", `/projects/${props.projectId}/requirements/matrix`),
      all(`/test-cases?project_id=${props.projectId}`),
    ]);
    matrix.value = data;
    cases.value = list;
  } catch (error) {
    ElMessage.error(errorMessage(error));
  } finally {
    busy.value = false;
  }
}

watch(() => props.projectId, load);
onMounted(load);

function openCreate() {
  editing.value = null;
  Object.assign(form, blank);
  dialog.value = true;
}
function openEdit(row: any) {
  editing.value = row;
  Object.assign(form, blank, {
    code: row.code,
    domain: row.domain,
    title: row.title,
    priority: row.priority || "P1",
    role: row.role || "",
    precondition: row.precondition || "",
    action: row.action || "",
    expect_ui: row.expect_ui || "",
    expect_code: row.expect_code || "",
    expect_db: row.expect_db || "",
    enabled: row.enabled !== false,
  });
  dialog.value = true;
}
function payload() {
  return {
    code: form.code.trim(),
    domain: form.domain.trim(),
    title: form.title.trim(),
    priority: form.priority,
    role: form.role.trim(),
    precondition: form.precondition.trim(),
    action: form.action.trim(),
    expect_ui: form.expect_ui.trim(),
    expect_code: form.expect_code.trim(),
    expect_db: form.expect_db.trim(),
    enabled: form.enabled,
  };
}
async function save() {
  if (!form.code.trim() || !form.title.trim()) {
    ElMessage.warning("编码与标题不能为空");
    return;
  }
  saving.value = true;
  try {
    if (editing.value) {
      await api("patch", `/requirements/${editing.value.id}`, payload());
    } else {
      await api("post", `/projects/${props.projectId}/requirements`, payload());
    }
    dialog.value = false;
    await load();
    ElMessage.success(editing.value ? "需求已更新" : "需求已建立");
  } catch (error) {
    ElMessage.error(errorMessage(error));
  } finally {
    saving.value = false;
  }
}

function openBind(row: any) {
  binding.value = row;
  picked.value = (row.cases || []).map((item: any) => item.id);
  keyword.value = "";
  bindDialog.value = true;
}
// 保存的是需求与用例的关联关系。取消关联不应删除原有用例。
async function saveBind() {
  saving.value = true;
  try {
    await api("put", `/requirements/${binding.value.id}/cases`, {
      case_ids: picked.value,
    });
    bindDialog.value = false;
    await load();
    ElMessage.success("关联用例已保存");
  } catch (error) {
    ElMessage.error(errorMessage(error));
  } finally {
    saving.value = false;
  }
}

async function disable(row: any) {
  try {
    await ElMessageBox.confirm(
      `停用后「${row.title}」不再进入矩阵，历史执行记录保留。`,
      "停用需求",
      { type: "warning", confirmButtonText: "停用", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    await api("delete", `/requirements/${row.id}`);
    await load();
    ElMessage.success("需求已停用");
  } catch (error) {
    ElMessage.error(errorMessage(error));
  }
}
</script>

<template>
  <div v-loading="busy" class="requirement-matrix">
    <div class="summary">
      <div class="summary-card">
        <small>需求覆盖</small>
        <strong>{{ coverage(summary?.requirement_coverage) }}</strong>
        <span class="muted">有用例认领的需求</span>
      </div>
      <div class="summary-card">
        <small>执行覆盖</small>
        <strong>{{ coverage(summary?.execution_coverage) }}</strong>
        <span class="muted">至少跑过一次的需求</span>
      </div>
      <div class="summary-card">
        <small>通过覆盖</small>
        <strong>{{ coverage(summary?.pass_coverage) }}</strong>
        <span class="muted">最近一次执行通过</span>
      </div>
      <div class="summary-card">
        <small>需求状态</small>
        <strong
          >{{ summary?.passed || 0 }} 通过 / {{ summary?.failed || 0 }} 失败</strong
        >
        <span class="muted"
          >{{ summary?.not_run || 0 }} 未执行 · {{ summary?.untested || 0 }} 未关联</span
        >
      </div>
    </div>

    <div class="section-toolbar">
      <h3>需求覆盖矩阵</h3>
      <div>
        <el-button @click="load">刷新</el-button>
        <el-button v-if="canEdit" type="primary" @click="openCreate">新建需求</el-button>
      </div>
    </div>
    <p class="muted">
      结论取每条需求下所有启用用例的最近一次完成结果；历史通过、目前失败，记失败。
    </p>

    <el-table :data="items" row-key="id" size="small" empty-text="还没有登记需求">
      <el-table-column label="编码" prop="code" width="130" />
      <el-table-column label="域" prop="domain" width="120" />
      <el-table-column label="需求" min-width="220">
        <template #default="{ row }">
          <div>{{ row.title }}</div>
          <small v-if="row.role" class="muted">角色：{{ row.role }}</small>
        </template>
      </el-table-column>
      <el-table-column label="优先级" prop="priority" width="80" />
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tooltip :content="hint(row.status)" placement="top">
            <el-tag :type="tone(row.status)" size="small">{{ label(row.status) }}</el-tag>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="用例" min-width="240">
        <template #default="{ row }">
          <el-tooltip :content="caseNames(row)" placement="top">
            <span>{{ (row.cases || []).length }} 条</span>
          </el-tooltip>
          <small v-if="row.cases?.length" class="muted"> · {{ caseNames(row) }}</small>
        </template>
      </el-table-column>
      <el-table-column label="最近执行" width="170">
        <template #default="{ row }">
          {{
            when(
              (row.cases || []).reduce(
                (last: string | null, item: any) =>
                  item.last_finished_at && (!last || item.last_finished_at > last)
                    ? item.last_finished_at
                    : last,
                null,
              ),
            )
          }}
        </template>
      </el-table-column>
      <el-table-column v-if="canEdit" label="操作" width="190" fixed="right">
        <template #default="{ row }">
          <el-button text size="small" @click="openEdit(row)">编辑</el-button>
          <el-button text size="small" @click="openBind(row)">关联用例</el-button>
          <el-button text size="small" type="danger" @click="disable(row)">停用</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialog" :title="editing ? '编辑需求' : '新建需求'" width="640px">
      <el-form label-width="92px">
        <el-form-item label="编码" required>
          <el-input v-model="form.code" placeholder="A-MAINT-01" :disabled="!!editing" />
        </el-form-item>
        <el-form-item label="域">
          <el-input v-model="form.domain" placeholder="维修 / 借用 / 台账" />
        </el-form-item>
        <el-form-item label="需求" required>
          <el-input v-model="form.title" placeholder="学生能提交报修并看到进度" />
        </el-form-item>
        <el-form-item label="优先级">
          <el-radio-group v-model="form.priority">
            <el-radio-button value="P0">P0</el-radio-button>
            <el-radio-button value="P1">P1</el-radio-button>
            <el-radio-button value="P2">P2</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="角色">
          <el-input v-model="form.role" placeholder="学生 / 实验室管理员 / 维修员" />
        </el-form-item>
        <el-form-item label="前置条件">
          <el-input v-model="form.precondition" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="操作">
          <el-input v-model="form.action" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="界面预期">
          <el-input v-model="form.expect_ui" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="接口预期">
          <el-input v-model="form.expect_code" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="数据预期">
          <el-input v-model="form.expect_db" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="bindDialog" title="关联用例" width="560px">
      <p class="muted">
        只有启用的用例参与判定；解绑不会删除用例，已停用的用例不显示。
      </p>
      <el-input v-model="keyword" placeholder="按用例名筛选" clearable />
      <el-checkbox-group v-model="picked" class="case-picker">
        <el-checkbox v-for="item in filteredCases" :key="item.id" :value="item.id">
          {{ item.name }}
        </el-checkbox>
      </el-checkbox-group>
      <template #footer>
        <el-button @click="bindDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveBind">保存关联</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.requirement-matrix {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.summary-card {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.summary-card strong {
  font-size: 20px;
}
.case-picker {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 320px;
  overflow: auto;
  margin-top: 10px;
}
</style>
