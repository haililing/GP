<script setup lang="ts">
function clone<T>(value: T): T {
  return value === undefined ? value : JSON.parse(JSON.stringify(value));
}
import { ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api, all, errorMessage } from "../api";
import KeywordHelp from "./KeywordHelp.vue";
const props = defineProps<{
  caseId?: number;
  template?: any;
  projectId: number;
  elements: any[];
  states: any[];
  secrets: any[];
}>();
const steps = ref<any[]>([]),
  busy = ref(false),
  editing = ref(-1),
  dialog = ref(false);
const model = ref<any>({});
const templates = ref<any[]>([]),
  chosenTemplate = ref<number>(),
  insertAfter = ref<number | undefined>(),
  helpOpen = ref(false);
const codes = ["OPEN", "CLICK", "INPUT", "WAIT", "SELECT", "ASSERT"];
const hints: Record<string, string> = {
  OPEN: "项目内路径。导航成功后可用后置状态确认业务结果。",
  CLICK: "等待唯一、可见、可操作目标后点击。",
  INPUT: "先清空再输入；敏感元素使用已配置凭据。",
  WAIT: "与前后状态共用本步骤总时间预算。",
  SELECT: "Element Plus 下拉仅支持按选项名称选择。",
  ASSERT: "在剩余预算内重试，记录实际结果与期望。",
};
function defaults(code = "OPEN") {
  return {
    step_no: 1,
    keyword_code: code,
    element_id: null,
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
    enabled: true,
    params:
      code === "OPEN"
        ? { path: "/" }
        : code === "INPUT"
          ? { value: "" }
          : code === "WAIT"
            ? { kind: "visible" }
            : code === "SELECT"
              ? { by: "label", option: "" }
              : code === "ASSERT"
                ? { kind: "visible" }
                : {},
  };
}
async function load() {
  try {
    const rows = (
      await api(
        "get",
        props.template
          ? `/step-templates/${props.template.id}`
          : `/test-cases/${props.caseId}/steps`,
      )
    ).steps;
    steps.value = rows.map((row: any) =>
      Object.fromEntries(Object.keys(defaults()).map((k) => [k, row[k]])),
    );
    if (!props.template)
      templates.value = (
        await all(`/step-templates?project_id=${props.projectId}`)
      ).filter((t) => t.enabled);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
watch(() => [props.caseId, props.template?.id], load, { immediate: true });
function edit(index: number) {
  editing.value = index;
  model.value = index < 0 ? defaults() : clone(steps.value[index]);
  dialog.value = true;
}
function changeCode(code: string) {
  const old = model.value;
  model.value = {
    ...defaults(code),
    enabled: old.enabled,
    timeout_ms: old.timeout_ms,
    precondition_state_id: old.precondition_state_id,
    expected_state_id: old.expected_state_id,
  };
}
function changeKind(kind: string) {
  model.value.element_id = null;
  model.value.params = {
    kind,
    ...([
      "text_equals",
      "text_contains",
      "value_equals",
      "url_contains",
    ].includes(kind)
      ? { expected: "" }
      : kind === "fixed"
        ? { duration_ms: 1000 }
        : kind === "load_state"
          ? { state: "domcontentloaded" }
          : {}),
  };
}
function needsElement(step: any) {
  return (
    ["CLICK", "INPUT", "SELECT"].includes(step.keyword_code) ||
    (["WAIT", "ASSERT"].includes(step.keyword_code) &&
      !["fixed", "url_contains", "load_state"].includes(step.params.kind))
  );
}
function accept() {
  if (editing.value < 0) steps.value.push(clone(model.value));
  else steps.value[editing.value] = clone(model.value);
  renumber();
  dialog.value = false;
}
function renumber() {
  steps.value.forEach((s, i) => {
    s.step_no = i + 1;
  });
}
function move(index: number, by: number) {
  const next = index + by;
  if (next < 0 || next >= steps.value.length) return;
  [steps.value[index], steps.value[next]] = [
    steps.value[next],
    steps.value[index],
  ];
  renumber();
}
async function save() {
  busy.value = true;
  try {
    renumber();
    const generated = await api(
      "post",
      `/steps/generate?project_id=${props.projectId}`,
      { steps: steps.value },
    );
    if (props.template) {
      const latest = await api("get", `/step-templates/${props.template.id}`);
      await api("patch", `/step-templates/${latest.id}`, {
        project_id: props.projectId,
        name: latest.name,
        description: latest.description,
        enabled: latest.enabled,
        steps: generated.steps,
      });
    } else await api("put", `/test-cases/${props.caseId}/steps`, generated);
    ElMessage.success("步骤已校验并保存");
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
async function applyTemplate() {
  if (!chosenTemplate.value) return ElMessage.warning("请选择准备模板");
  busy.value = true;
  try {
    renumber();
    const generated = await api(
      "post",
      `/steps/generate?project_id=${props.projectId}`,
      { steps: steps.value },
    );
    await api("put", `/test-cases/${props.caseId}/steps`, generated);
    await api("post", `/step-templates/${chosenTemplate.value}/apply`, {
      case_id: props.caseId,
      insert_after: insertAfter.value ?? null,
    });
    await load();
    ElMessage.success("已保存当前步骤并独立展开模板");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <div v-if="!template" class="section-toolbar template-apply">
    <el-select
      v-model="chosenTemplate"
      placeholder="选择准备模板"
      style="max-width: 260px"
      ><el-option
        v-for="t in templates"
        :key="t.id"
        :value="t.id"
        :label="t.name"
    /></el-select>
    <el-input-number
      v-model="insertAfter"
      :min="0"
      :max="steps.length"
      placeholder="留空追加"
    />
    <span class="muted">插入到第几步之后；0 为开头，留空为末尾</span>
    <el-button :loading="busy" @click="applyTemplate">保存并展开模板</el-button>
  </div>
  <div class="section-toolbar">
    <span class="muted">每个用例独立执行，请包含自身登录与准备步骤。</span>
    <div>
      <el-button text @click="helpOpen = true">关键字帮助</el-button>
      <el-button @click="edit(-1)">＋ 添加步骤</el-button
      ><el-button type="primary" :loading="busy" @click="save"
        >校验并保存步骤</el-button
      >
    </div>
  </div>
  <el-dialog
    v-model="helpOpen"
    title="关键字帮助"
    width="800px"
    destroy-on-close
    ><KeywordHelp v-if="helpOpen"
  /></el-dialog>
  <el-empty v-if="!steps.length" description="添加第一个关键字步骤" />
  <div v-for="(step, index) in steps" :key="index" class="step-row">
    <span class="step-number">{{ index + 1 }}</span
    ><el-tag>{{ step.keyword_code }}</el-tag>
    <div class="step-description">
      <strong>{{
        elements.find((e) => e.id === step.element_id)?.name ||
        step.params.path ||
        step.params.kind ||
        "操作步骤"
      }}</strong
      ><small
        >{{ step.enabled ? "启用" : "停用" }} ·
        {{ step.timeout_ms || "默认" }} ms<span
          v-if="step.precondition_state_id || step.expected_state_id"
        >
          · 包含状态检查</span
        ></small
      >
    </div>
    <el-button text :disabled="index === 0" @click="move(index, -1)"
      >上移</el-button
    ><el-button
      text
      :disabled="index === steps.length - 1"
      @click="move(index, 1)"
      >下移</el-button
    ><el-button text @click="edit(index)">编辑</el-button
    ><el-button
      text
      type="danger"
      @click="
        steps.splice(index, 1);
        renumber();
      "
      >删除</el-button
    >
  </div>
  <el-dialog
    v-model="dialog"
    :title="editing < 0 ? '添加步骤' : '编辑步骤'"
    width="660px"
    ><el-form label-position="top"
      ><div class="form-grid">
        <el-form-item label="关键字"
          ><el-select v-model="model.keyword_code" @change="changeCode"
            ><el-option
              v-for="code in codes"
              :key="code"
              :value="code"
              :label="code" /></el-select></el-form-item
        ><el-form-item label="超时（毫秒，留空使用默认）"
          ><el-input-number
            v-model="model.timeout_ms"
            :min="100"
            :max="120000"
            :value-on-clear="null"
        /></el-form-item>
      </div>
      <el-alert
        :title="hints[model.keyword_code]"
        :closable="false"
        type="info"
      /><el-form-item v-if="model.keyword_code === 'OPEN'" label="项目内路径"
        ><el-input
          v-model="model.params.path"
          placeholder="/login" /></el-form-item
      ><el-form-item
        v-if="['WAIT', 'ASSERT'].includes(model.keyword_code)"
        label="判断类型"
        ><el-select v-model="model.params.kind" @change="changeKind"
          ><el-option
            v-for="kind in model.keyword_code === 'WAIT'
              ? ['fixed', 'visible', 'hidden', 'url_contains', 'load_state']
              : [
                  'visible',
                  'hidden',
                  'text_equals',
                  'text_contains',
                  'value_equals',
                  'url_contains',
                ]"
            :key="kind"
            :value="kind"
            :label="kind" /></el-select></el-form-item
      ><el-form-item v-if="needsElement(model)" label="目标元素"
        ><el-select v-model="model.element_id" filterable
          ><el-option
            v-for="el in elements.filter(
              (e) =>
                e.enabled && e.allowed_actions.includes(model.keyword_code),
            )"
            :key="el.id"
            :value="el.id"
            :label="el.name" /></el-select></el-form-item
      ><template v-if="model.keyword_code === 'INPUT'"
        ><el-form-item label="输入方式"
          ><el-radio-group
            :model-value="
              typeof model.params.value === 'object' ? 'secret' : 'text'
            "
            @change="
              (value: any) =>
                (model.params.value =
                  value === 'secret' ? { secret_ref: '' } : '')
            "
            ><el-radio value="text">普通文本</el-radio
            ><el-radio value="secret">安全凭据引用</el-radio></el-radio-group
          ></el-form-item
        ><el-form-item
          v-if="typeof model.params.value === 'object'"
          label="凭据引用"
          ><el-select v-model="model.params.value.secret_ref"
            ><el-option
              v-for="s in secrets.filter((s) => s.enabled)"
              :key="s.id"
              :label="s.name"
              :value="s.name" /></el-select></el-form-item
        ><el-form-item v-else label="输入文本"
          ><el-input
            v-model="model.params.value"
            placeholder="支持 ${TASK_ID}、${RUN_ID}、${CASE_RUN_ID}" /></el-form-item></template
      ><template v-if="model.keyword_code === 'SELECT'"
        ><el-form-item label="选项匹配方式"
          ><el-select v-model="model.params.by"
            ><el-option value="label" label="名称 label" /><el-option
              value="value"
              label="值 value（原生下拉）" /></el-select></el-form-item
        ><el-form-item label="选项"
          ><el-input v-model="model.params.option" /></el-form-item></template
      ><el-form-item v-if="'expected' in model.params" label="期望值"
        ><el-input v-model="model.params.expected" /></el-form-item
      ><el-form-item
        v-if="model.params.kind === 'fixed'"
        label="等待时长（毫秒）"
        ><el-input-number
          v-model="model.params.duration_ms"
          :min="0"
          :max="10000" /></el-form-item
      ><el-form-item v-if="model.params.kind === 'load_state'" label="加载状态"
        ><el-select v-model="model.params.state"
          ><el-option value="domcontentloaded" /><el-option
            value="load" /></el-select
      ></el-form-item>
      <div class="form-grid">
        <el-form-item label="前置状态（可选）"
          ><el-select
            v-model="model.precondition_state_id"
            clearable
            @clear="model.precondition_state_id = null"
            ><el-option
              v-for="state in states.filter((s) => s.enabled)"
              :key="state.id"
              :value="state.id"
              :label="state.name" /></el-select></el-form-item
        ><el-form-item label="后置状态（可选）"
          ><el-select
            v-model="model.expected_state_id"
            clearable
            @clear="model.expected_state_id = null"
            ><el-option
              v-for="state in states.filter((s) => s.enabled)"
              :key="state.id"
              :value="state.id"
              :label="state.name" /></el-select
        ></el-form-item>
      </div>
      <el-checkbox v-model="model.enabled">启用此步骤</el-checkbox></el-form
    ><template #footer
      ><el-button @click="dialog = false">取消</el-button
      ><el-button type="primary" @click="accept"
        >加入步骤列表</el-button
      ></template
    ></el-dialog
  >
</template>
