<script setup lang="ts">
// AuthzPanel.vue　业务授权检查界面。
// 按项目登记访问目标，生成不同业务角色的检查用例，再读取执行结果。

import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, errorMessage } from "../api";

const props = defineProps<{ projectId: number; canWrite?: boolean }>();

const endpoints = ref<any[]>([]);
const tasks = ref<any[]>([]);
const taskId = ref<number>();
const report = ref<any>(null);
const busy = ref(false);
const importing = ref(false);
const draft = ref("");
const form = ref({
  role: "student",
  api_prefix: "/dev-api",
  expect_code: 403,
  only_mutating: true,
});

const verdictTone: Record<string, string> = {
  OK: "success",
  BYPASS: "danger",
  EXPIRED: "warning",
  REACHED: "warning",
  NOT_RUN: "info",
  OTHER: "info",
};

const summaryRows = computed(() =>
  Object.entries(report.value?.summary || {}).map(([key, count]) => ({ key, count })),
);

async function load() {
  try {
    const [list, page] = await Promise.all([
      api("get", `/projects/${props.projectId}/authz/endpoints`),
      api("get", `/tasks?project_id=${props.projectId}&page_size=20`),
    ]);
    endpoints.value = list.items || [];
    tasks.value = page.items || [];
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
onMounted(load);

/** 导入的清单来自扫描脚本，允许两种写法：JSON 数组，或每行 `METHOD path [perm]`。 */
// 先把用户粘贴的配置整理成目标列表，发现格式错误时可以在提交前纠正。
function parseDraft(text: string): any[] {
  const trimmed = text.trim();
  if (!trimmed) throw new Error("清单为空");
  if (trimmed.startsWith("[")) {
    const rows = JSON.parse(trimmed);
    return rows.map((row: any) => ({
      method: String(row.method || row.verb || "").toUpperCase(),
      path: String(row.path || row.url || ""),
      perm: String(row.perm || row.permission || ""),
      mutating: Boolean(row.mutating ?? row.write ?? !["GET", "HEAD"].includes(String(row.method || "").toUpperCase())),
    }));
  }
  return trimmed
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const [method, path, perm] = line.split(/\s+/);
      return {
        method: method.toUpperCase(),
        path,
        perm: perm || "",
        mutating: !["GET", "HEAD"].includes(method.toUpperCase()),
      };
    });
}

async function importEndpoints() {
  if (!props.canWrite) return;
  let items: any[];
  try {
    items = parseDraft(draft.value);
  } catch (e: any) {
    return ElMessage.warning(`清单解析失败：${e.message}`);
  }
  importing.value = true;
  try {
    const result = await api("post", `/projects/${props.projectId}/authz/endpoints`, { items });
    ElMessage.success(
      `已导入：新增 ${result.created}，更新 ${result.updated}，停用 ${result.disabled}`,
    );
    draft.value = "";
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    importing.value = false;
  }
}

async function generate() {
  if (!props.canWrite) return;
  busy.value = true;
  try {
    const result = await api("post", `/projects/${props.projectId}/authz/generate`, form.value);
    ElMessage.success(
      `已生成：新增 ${result.created} 条用例，更新 ${result.updated}，停用 ${result.disabled}`,
    );
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}

// 生成用例与查看结果分两步，报告需要对应实际执行任务。
async function loadReport() {
  if (!taskId.value) return ElMessage.warning("请先选择一次运行");
  busy.value = true;
  try {
    report.value = await api(
      "get",
      `/projects/${props.projectId}/authz/report?task_id=${taskId.value}`,
    );
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="panel">
    <div class="section-toolbar">
      <div>
        <h3>接口越权矩阵</h3>
        <p class="muted">
          清单跟着项目走：导入一次，之后每个接口生成一条用例，失败互相隔离。
          判定在报告里，不写死在用例里——改期望不用重建用例。
        </p>
      </div>
      <el-tag>{{ endpoints.length }} 个接口</el-tag>
    </div>

    <el-tabs>
      <el-tab-pane label="① 接口清单">
        <div v-if="canWrite" class="section-toolbar">
          <span class="muted">粘贴 JSON 数组，或每行 <code>METHOD path [perm]</code></span>
          <el-button :loading="importing" :disabled="!draft.trim()" @click="importEndpoints">
            导入（整体替换）
          </el-button>
        </div>
        <el-input
          v-if="canWrite"
          v-model="draft"
          type="textarea"
          :rows="6"
          placeholder='POST /asset/device asset:device:add&#10;DELETE /asset/device/{id} asset:device:remove'
        />
        <el-table v-if="endpoints.length" :data="endpoints" size="small" max-height="320">
          <el-table-column prop="method" label="方法" width="90" />
          <el-table-column prop="path" label="路径" min-width="240" />
          <el-table-column prop="perm" label="权限串" min-width="180" />
          <el-table-column label="写接口" width="90">
            <template #default="{ row }">{{ row.mutating ? "是" : "否" }}</template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="row.enabled ? 'success' : 'info'">
                {{ row.enabled ? "启用" : "停用" }}
              </el-tag>
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-else description="还没有导入接口清单" />
      </el-tab-pane>

      <el-tab-pane v-if="canWrite" label="按角色生成用例">
        <el-form label-width="120px" size="small">
          <el-form-item label="逻辑角色">
            <el-input v-model="form.role" style="width: 220px" />
            <span class="muted inline-hint">项目里绑定了凭据的角色名（如 student）</span>
          </el-form-item>
          <el-form-item label="接口前缀">
            <el-input v-model="form.api_prefix" style="width: 220px" />
          </el-form-item>
          <el-form-item label="期望业务码">
            <el-input-number v-model="form.expect_code" :min="100" :max="599" />
          </el-form-item>
          <el-form-item label="只测写接口">
            <el-switch v-model="form.only_mutating" />
            <span class="muted inline-hint">读接口低权角色本来就该看得见</span>
          </el-form-item>
          <el-form-item>
            <el-button
              type="primary"
              :loading="busy"
              @click="generate"
            >
              生成逐接口用例
            </el-button>
          </el-form-item>
        </el-form>
      </el-tab-pane>

      <el-tab-pane label="③ 差异表">
        <div class="section-toolbar">
          <el-select v-model="taskId" filterable placeholder="选择一次运行" style="width: 320px">
            <el-option
              v-for="item in tasks"
              :key="item.id"
              :label="`#${item.id} ${item.status} · ${item.created_at}`"
              :value="item.id"
            />
          </el-select>
          <el-button :loading="busy" :disabled="!taskId" @click="loadReport">出差异表</el-button>
        </div>
        <template v-if="report">
          <div class="section-toolbar">
            <span>共 {{ report.total }} 条</span>
            <el-tag
              v-for="item in summaryRows"
              :key="item.key"
              size="small"
              :type="(verdictTone[item.key] as any) || 'info'"
            >
              {{ item.key }} {{ item.count }}
            </el-tag>
          </div>
          <el-table :data="report.rows" size="small" max-height="420">
            <el-table-column label="判定" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="(verdictTone[row.verdict] as any) || 'info'">
                  {{ row.verdict }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="role" label="角色" width="110" />
            <el-table-column prop="endpoint" label="接口" min-width="240" />
            <el-table-column prop="http_status" label="HTTP" width="80" />
            <el-table-column prop="body_code" label="业务码" width="90" />
            <el-table-column prop="expected" label="期望" width="80" />
            <el-table-column prop="body" label="响应摘要" min-width="200" />
          </el-table>
          <p class="muted">
            BYPASS 是越权；REACHED 只说明进了业务层（参数校验先于权限判定），不等于越权；
            EXPIRED 是会话失效，必须重跑才有结论。
          </p>
        </template>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>
