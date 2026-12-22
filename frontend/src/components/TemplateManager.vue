<script setup lang="ts">
// TemplateManager.vue　步骤模板管理。
// 将常用的操作组合保留为模板，方便其他用例重复使用。

import { onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { all, api, errorMessage } from "../api";
import StepEditor from "./StepEditor.vue";
import { manageResource } from "../lifecycle";
const props = defineProps<{
  projectId: number;
  cases: any[];
  elements: any[];
  states: any[];
  secrets: any[];
  readonly?: boolean;
  canManage?: boolean;
}>();
const rows = ref<any[]>([]),
  editing = ref<any>(null),
  dialog = ref(false),
  source = ref<number>(),
  name = ref("");
const meta = ref<any>(null);
async function load() {
  try {
    rows.value = await all(`/step-templates?project_id=${props.projectId}`);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
onMounted(load);
watch(
  () => props.projectId,
  () => {
    editing.value = null;
    load();
  },
);
// 测试用例 · 从用例创建步骤模板
// 读取源用例的步骤作为模板内容，应用时再合并到目标用例的步骤列表。
async function create() {
  try {
    if (!source.value) throw new Error("请选择已经保存步骤的来源用例");
    const steps = (
      await api("get", `/test-cases/${source.value}/steps`)
    ).steps.map((s: any) =>
      Object.fromEntries(
        [
          "step_no",
          "keyword_code",
          "session",
          "section",
          "element_id",
          "params",
          "precondition_state_id",
          "expected_state_id",
          "timeout_ms",
          "enabled",
        ].map((k) => [k, s[k]]),
      ),
    );
    editing.value = await api("post", "/step-templates", {
      project_id: props.projectId,
      name: name.value,
      description: "",
      enabled: true,
      steps,
    });
    dialog.value = false;
    await load();
    ElMessage.success("已复制为独立模板，可继续编辑组合步骤");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
// 编辑模板名称等资料和编排模板步骤分开处理。
async function saveMeta() {
  try {
    await api("patch", `/step-templates/${meta.value.id}`, {
      project_id: props.projectId,
      name: meta.value.name,
      description: meta.value.description,
      enabled: meta.value.enabled,
      steps: meta.value.steps,
    });
    meta.value = null;
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
// 停用影响后续选择，已复制到其他用例的步骤属于相应的用例。
async function disable(row: any) {
  try {
    await api("delete", `/step-templates/${row.id}`);
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
async function purge(row: any) {
  if (await manageResource(props.projectId, "template", row, "purge")) await load();
}
</script>
<template>
  <template v-if="editing"
    ><div class="section-toolbar">
      <h3>{{ editing.name }} · 准备模板步骤</h3>
      <el-button
        @click="
          editing = null;
          load();
        "
        >返回模板</el-button
      >
    </div>
    <StepEditor
      :readonly="readonly"
      :template="editing"
      :project-id="projectId"
      :elements="elements"
      :states="states"
      :secrets="secrets"
  /></template>
  <template v-else
    ><div class="section-toolbar">
      <div>
        <h3>准备模板</h3>
        <p class="muted">
          登录与数据准备组合。应用时复制为目标用例的独立步骤，源修改不影响已展开用例。
        </p>
      </div>
      <el-button
        v-if="!readonly"
        @click="
          name = '';
          source = undefined;
          dialog = true;
        "
        >从用例创建模板</el-button
      >
    </div>
    <el-table :data="rows" empty-text="保存一个准备用例后，可复制为模板"
      ><el-table-column prop="name" label="名称" /><el-table-column
        label="步骤"
        width="80"
        ><template #default="{ row }">{{
          row.steps.length
        }}</template></el-table-column
      ><el-table-column label="状态" width="80"
        ><template #default="{ row }">{{
          row.enabled ? "启用" : "停用"
        }}</template></el-table-column
        ><el-table-column label="操作" width="340"
        ><template #default="{ row }"
          ><el-button text type="primary" @click="editing = row"
            >{{ readonly ? "查看步骤" : "编排步骤" }}</el-button
          ><el-button v-if="!readonly" text @click="meta = JSON.parse(JSON.stringify(row))"
            >编辑</el-button
          ><el-button v-if="!readonly && row.enabled" text type="danger" @click="disable(row)"
            >停用</el-button
          ><el-button v-if="canManage" text type="danger" @click="purge(row)">永久删除</el-button></template
        ></el-table-column
      ></el-table
    >
  </template>
  <el-dialog v-model="dialog" title="从用例创建准备模板" width="520px"
    ><el-form label-position="top"
      ><el-form-item label="模板名称"
        ><el-input v-model="name" maxlength="120" /></el-form-item
      ><el-form-item label="来源用例（复制全部已保存步骤）"
        ><el-select v-model="source"
          ><el-option
            v-for="c in cases"
            :key="c.id"
            :label="c.name"
            :value="c.id" /></el-select></el-form-item
      ><el-button type="primary" @click="create"
        >创建独立模板</el-button
      ></el-form
    ></el-dialog
  >
  <el-dialog
    :model-value="!!meta"
    title="编辑准备模板"
    width="520px"
    @close="meta = null"
    ><el-form v-if="meta" label-position="top"
      ><el-form-item label="名称"
        ><el-input v-model="meta.name" maxlength="120" /></el-form-item
      ><el-form-item label="用途说明"
        ><el-input v-model="meta.description" type="textarea" /></el-form-item
      ><el-form-item label="启用"
        ><el-switch v-model="meta.enabled" /></el-form-item
      ><el-button type="primary" @click="saveMeta">保存模板</el-button></el-form
    ></el-dialog
  >
</template>
