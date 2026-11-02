<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { all, api, errorMessage } from "../api";
import StepEditor from "./StepEditor.vue";
const props = defineProps<{
  projectId: number;
  cases: any[];
  elements: any[];
  states: any[];
  secrets: any[];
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
async function disable(row: any) {
  try {
    await api("delete", `/step-templates/${row.id}`);
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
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
      ><el-table-column label="操作" width="260"
        ><template #default="{ row }"
          ><el-button text type="primary" @click="editing = row"
            >编排步骤</el-button
          ><el-button text @click="meta = JSON.parse(JSON.stringify(row))"
            >编辑</el-button
          ><el-button text type="danger" @click="disable(row)"
            >停用</el-button
          ></template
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
