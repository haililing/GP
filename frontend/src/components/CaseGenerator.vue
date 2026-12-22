<script setup lang="ts">
/**
 * 规则式测试用例自动生成向导组件（CaseGenerator.vue）。
 *
 * 职责概述：
 * 1. 配置阶段：按角色过滤可访问的目标页面与控件，收集场景（查询/新增/修改/删除/表单/登录/自定义）、场景专属动作按钮、业务操作行及期望结果（支持表格按唯一列锁行核对多个字段）。
 * 2. 预览与保存阶段：先调 POST /steps/generate-case 生成带来源标注的步骤草稿并交由 StepEditor 在线微调，确认后调 POST /test-cases/from-generated 在单事务内落库用例与步骤。
 */

import { computed, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, all, errorMessage } from "../api";
import StepEditor from "./StepEditor.vue";
import { isPageBody } from "../assertionTarget";

// region 项目资源与表单类型
const props = defineProps<{
  projectId: number;
  loginPage?: string;
  loginPath?: string;
  roles: string[];
  pages: any[];
  elements: any[];
  states: any[];
  secrets: any[];
}>();

// props 由工作台传入。子组件通过 emit 通知工作台保存完成或关闭窗口，
// 工作台再决定是否刷新用例列表。
const emit = defineEmits<{
  (e: "close"): void;
  (e: "saved", row: any): void;
}>();
// 下拉界面显示中文名称，实际传递的场景代码与后端 case_generator 的分支对应。
const scenarios = {
  QUERY: "查询",
  CREATE: "新增",
  UPDATE: "修改",
  DELETE: "删除",
  FORM: "表单提交",
  LOGIN: "登录",
  CUSTOM: "自定义",
};
type Scenario = keyof typeof scenarios;
const actionLabels: Record<string, string> = {
  INPUT: "输入",
  CLICK: "点击",
  SELECT: "选择",
  WAIT: "等待",
  HOVER: "悬停",
};
const checks: Record<string, string> = {
  text_contains: "文本包含",
  text_equals: "文本等于",
  value_equals: "输入值等于",
  visible: "元素可见",
  hidden: "元素不可见",
  url_contains: "网址包含",
  count_equals: "数量等于",
};
const scopes = { main: "主页面", dialog: "弹窗", drawer: "抽屉" };
// endregion

// region 生成配置与表单状态
const scenario = ref<Scenario>("QUERY"),
  name = ref(""),
  description = ref(""),
  page = ref<number>(),
  role = ref("");

// autoLogin、navigate、autoWait 分别决定是否自动补登录、
// 打开页面和等待。它们决定如何生成步骤，不会立刻操作被测网页。
const autoLogin = ref(true),
  navigate = ref(true),
  autoWait = ref(true),
  mode = ref("submit"),
  trigger = ref("auto"),
  confirmScope = ref("dialog");

// buttons 保存有固定业务用途的元素编号，例如提交按钮。
// actions 是用户按顺序添加的操作，results 则描述如何判断成功。
const buttons = ref<Record<string, number | undefined>>({});
const actions = ref<
  {
    id?: number;
    code: string;
    value: string;
    scope: string;
    transition: string;
    query?: string;
    key: number;
  }[]
>([]);
type Check = {
  id?: number;
  kind: string;
  value: string;
  key: number;
  key_field: string;
  key_value: string;
  fields: { column: string; kind: string; value: string }[];
};
const results = ref<Check[]>([]);

// uid 只为前端表单行生成稳定的标记。拖动换序后 Vue 还能认出原来那一行，
// 它与数据库的元素编号无关。
let uid = 0;

// draft 为空时显示配置。有了预览就显示步骤编辑器，editor 指向这个子组件，
// 保存时需要向它取回修改后的步骤。
const draft = ref<any>(),
  editor = ref<InstanceType<typeof StepEditor>>(),
  busy = ref(false),
  error = ref("");
const dirty = ref(false);
const active = ref<string[]>([]);
// endregion

// region 测试用例 · 操作行、控件类型与断言目标
onMounted(async () => {
  try {
    active.value = (await all("/keywords"))
      .filter((k) => k.enabled)
      .map((k) => k.code);
  } catch (e) {
    error.value = errorMessage(e);
  }
});

// computed 根据传入的项目资源计算候选项。
// 切换项目后不应该继续提供已经停用的页面或元素。
const roleNames: Record<string, string> = {
  student: "学生",
  teacher: "教师",
  manager: "实验室负责人",
  asset: "资产管理员",
  technician: "维修人员",
  finance: "财务人员",
  audit: "审计人员",
  sysadmin: "系统管理员",
};
const pages = computed(() => props.pages.filter((p) => p.enabled));
const targetPages = computed(() =>
  pages.value.filter(
    (p) =>
      !autoLogin.value ||
      ((!props.loginPage || p.page_key !== props.loginPage) &&
        (!props.loginPath || p.path !== props.loginPath) &&
        (!role.value ||
          !Object.keys(p.menu_labels || {}).length ||
          Object.prototype.hasOwnProperty.call(p.menu_labels, role.value))),
  ),
);
function menuName(p: any) {
  return (autoLogin.value && p.menu_labels?.[role.value]) || p.name;
}
const elements = computed(() =>
  props.elements.filter(
    (e) =>
      e.enabled &&
      !isPageBody(e) &&
      pages.value.some((p) => p.id === e.page_id),
  ),
);
const crossPage = ref(false);
const candidates = computed(() =>
  elements.value.filter(
    (e) => loginOnly.value || crossPage.value || e.page_id === page.value,
  ),
);
function label(e: any) {
  const owner = pages.value.find((p) => p.id === e.page_id);
  return [
    e.page_id !== page.value && owner ? menuName(owner) : "",
    e.business?.region,
    e.name,
  ]
    .filter(Boolean)
    .join(" · ");
}
function allowed(code: string) {
  return candidates.value.filter(
    (e) => e.allowed_actions.includes(code) && active.value.includes(code),
  );
}
function element(id?: number) {
  return elements.value.find((e) => e.id === id);
}
function columns(id?: number): string[] {
  return element(id)?.business?.columns || [];
}
function isTable(r: Check) {
  return columns(r.id).length > 0;
}
// 断言目标按控件所在区域分组。登记了列名的表格优先展示，便于选择按编号核对某行的检查方式。
const assertionGroups = computed(() => {
  const groups = new Map<string, any[]>();
  for (const e of allowed("ASSERT")) {
    const title = columns(e.id).length
      ? "表格与记录"
      : e.business?.region || "页面控件";
    if (!groups.has(title)) groups.set(title, []);
    groups.get(title)!.push(e);
  }
  return [...groups]
    .map(([title, items]) => ({ title, items }))
    .sort(
      (a, b) =>
        Number(b.title === "表格与记录") - Number(a.title === "表格与记录"),
    );
});
// 切换目标后清空上一张表的定位列和检查字段，防止把旧列名提交给新控件。
function changeTarget(r: Check) {
  r.value = "";
  r.key_field = columns(r.id)[0] || "";
  r.key_value = "";
  r.fields = [];
  r.kind = isTable(r) ? "fields" : "text_contains";
  if (isTable(r)) addField(r);
}
function addField(r: Check) {
  r.fields.push({ column: "", kind: "cell_equals", value: "" });
}
// 根据控件支持的动作和所在区域初始化操作行，后续仍允许用户调整。
function selectAction(row: (typeof actions.value)[number]) {
  const meta = element(row.id)?.business;
  row.code = options(row.id)[0] || "";
  row.scope = meta?.region === "弹窗" ? "dialog" : "main";
  row.query = "";
  row.value = meta?.checkbox ? "checked" : "";
}
watch(targetPages, (list) => {
  if (page.value && !list.some((p) => p.id === page.value))
    page.value = undefined;
});
watch(page, () => {
  buttons.value = {};
  actions.value = [];
  results.value = [];
  crossPage.value = false;
});
watch(trigger, () => {
  delete buttons.value.trigger_element_id;
});

// 例如输入框可能允许 INPUT 和 CLICK。最终选项还要满足当前生成器支持、
// 平台已启用和元素允许这几个条件。
function options(id?: number) {
  return ["SELECT", "INPUT", "CLICK", "WAIT", "HOVER"].filter(
    (code) =>
      active.value.includes(code) &&
      element(id)?.allowed_actions.includes(code),
  );
}
function addAction() {
  actions.value.push({
    code: "",
    value: "",
    scope: "main",
    transition: "stay",
    key: ++uid,
  });
}
function addCheck() {
  const r: Check = {
    kind: "text_contains",
    value: "",
    key: ++uid,
    key_field: "",
    key_value: "",
    fields: [],
  };
  const tables = allowed("ASSERT").filter(
    (e) => columns(e.id).length && e.page_id === page.value,
  );
  if (tables.length === 1 && scenario.value === "QUERY") {
    r.id = tables[0].id;
    changeTarget(r);
  }
  results.value.push(r);
}
function shift(index: number, delta: number) {
  // splice 先从原位置拿出一行，再插入目标位置。
  // 直接移动原对象能保留这行的输入内容和唯一标记。
  const [row] = actions.value.splice(index, 1);
  actions.value.splice(index + delta, 0, row);
}
// 随场景变化展示不同的按钮字段。新增需要提交入口，查询可以配置为自动触发。
const fields = computed(() => {
  // 按当前业务场景动态组装专属控制按钮配置项（[请求字段名, 界面显示标签]）。
  const entries: [string, string][] = [];
  if (scenario.value === "QUERY" && trigger.value === "button")
    entries.push(["trigger_element_id", "查询按钮"]);
  if (["CREATE", "UPDATE"].includes(scenario.value))
    entries.push([
      "entry_element_id",
      scenario.value === "CREATE" ? "新增入口（可选）" : "编辑入口",
    ]);
  if (["UPDATE", "DELETE"].includes(scenario.value))
    entries.push([
      "target_element_id",
      scenario.value === "DELETE"
        ? "待删除的记录"
        : "修改目标（已选入口可省略）",
    ]);
  if (["CREATE", "UPDATE", "FORM"].includes(scenario.value))
    entries.push(["submit_element_id", "提交或保存按钮"]);
  if (scenario.value === "DELETE")
    entries.push(
      ["delete_element_id", "删除按钮"],
      ["confirm_element_id", "确认按钮（可选）"],
    );
  return entries;
});
// 表单包含多行操作和断言。深度监听也会捕获用户只改了某一行输入值的情况。
watch(
  [
    scenario,
    name,
    description,
    page,
    role,
    autoLogin,
    navigate,
    autoWait,
    mode,
    trigger,
    confirmScope,
    buttons,
    actions,
    results,
  ],
  () => (dirty.value = true),
  { deep: true },
);
// 更换场景时清理上一个场景的按钮选择，避免把新增表单的保存按钮用于删除操作。
watch(scenario, () => {
  buttons.value = {};
  mode.value = "submit";
  trigger.value = "auto";
  error.value = "";
});
const loginOnly = computed(() => scenario.value === "LOGIN");
// endregion

// region 返回编辑与放弃草稿
// 预览也可能包含手动调整。关闭对话框前检查用户是否愿意丢弃当前工作。
async function canDiscard() {
  if (busy.value) return false;
  if (!dirty.value && !draft.value) return true;
  try {
    await ElMessageBox.confirm(
      "未保存的配置和预览步骤将丢失。",
      "放弃生成用例？",
      {
        confirmButtonText: "放弃修改",
        cancelButtonText: "继续编辑",
      },
    );
    return true;
  } catch {
    return false;
  }
}
defineExpose({ canDiscard });
async function close() {
  if (await canDiscard()) emit("close");
}
async function back() {
  // 返回配置页会丢弃已生成的预览。如果用户在预览里手工改过步骤，
  // 应在清空 draft 之前确认。
  if (editor.value?.dirty) {
    try {
      await ElMessageBox.confirm(
        "返回后将保留配置，放弃对预览步骤的修改。",
        "返回配置？",
        {
          confirmButtonText: "返回配置",
          cancelButtonText: "继续编辑",
        },
      );
    } catch {
      return;
    }
  }
  draft.value = undefined;
  error.value = "";
}
// endregion

// region 测试用例 · 生成请求与参数转换
// 把表单行转换为关键字操作参数。敏感值只传 secret_ref，预览草稿不保存凭据明文。
function operation(row: (typeof actions.value)[number], index: number) {
  const el = element(row.id);
  if (!el || !options(row.id).includes(row.code))
    throw new Error("请补全第 " + (index + 1) + " 行的元素和操作");
  let params = {};

  // 同样是输入，普通元素传文字，敏感元素传凭据引用。后端执行到这一步时才会取出真正的值。
  if (row.code === "INPUT")
    params = { value: el.sensitive ? { secret_ref: row.value } : row.value };
  if (row.code === "CLICK" && el.business?.checkbox)
    params = { check_state: row.value || "checked" };
  if (row.code === "SELECT")
    params = {
      by: "label",
      option: row.value,
      ...(row.query ? { query: row.query } : {}),
    };
  if (row.code === "WAIT") params = { kind: row.value || "visible" };
  return {
    keyword_code: row.code,
    element_id: row.id,
    params,
    scope: row.scope,

    // 主动打开另一个页面与点击后网站自己跳转是两种行为。后者只更新定位上下文，
    // 重复打开地址可能清空刚填写的内容。
    navigate: row.transition === "open",
    expects_navigation: row.transition === "jump",
  };
}
// 汇总场景、角色、页面、操作和期望，保留操作行顺序供后端规则展开。
function request() {
  if (!name.value.trim()) throw new Error("请填写用例名称");
  if ((loginOnly.value || autoLogin.value) && !role.value)
    throw new Error("请选择登录角色");
  if (!loginOnly.value && !page.value) throw new Error("请选择目标页面");
  // 逐条整理期望，保留目标元素和比较方式，供生成器构建 ASSERT 步骤。
  const assertions = results.value.flatMap((r, i): any[] => {
    if (isTable(r)) {
      const base = {
        target_element_id: r.id,
        key_field: r.key_field,
        key_value: r.key_value.trim(),
      };
      if (r.kind === "row_count") {
        if (!/^\d+$/.test(r.value.trim()))
          throw new Error("请填写非负整数行数");
        return [
          { target_element_id: r.id, kind: r.kind, value: Number(r.value) },
        ];
      }
      if (!base.key_field || !base.key_value)
        throw new Error("请填写用于定位记录的列和值");
      if (r.kind !== "fields") return [{ ...base, kind: r.kind }];
      if (
        !r.fields.length ||
        r.fields.some((f) => !f.column || !f.value.trim())
      )
        throw new Error("请补全需要检查的字段和期望值");
      return r.fields.map((f) => ({ ...base, ...f }));
    }
    // 网站地址属于整个页面，其他检查通常需要目标元素。先检查必填项才能告诉用户哪一行有错。
    if (r.kind !== "url_contains" && !r.id)
      throw new Error("请选择第 " + (i + 1) + " 条期望结果的检查元素");
    if (!["visible", "hidden"].includes(r.kind) && !r.value.trim())
      throw new Error("请填写期望值");

    // 数量比较要求合法的数字，不能把任意输入文字当作元素个数。
    if (r.kind === "count_equals" && !/^\d+$/.test(r.value.trim()))
      throw new Error("期望数量应为非负整数");
    return [
      {
        kind: r.kind,
        target_element_id: r.kind === "url_contains" ? undefined : r.id,
        value: ["visible", "hidden"].includes(r.kind)
          ? undefined
          : r.kind === "count_equals"
            ? Number(r.value)
            : r.value,
      },
    ];
  });

  // 这里组装的是生成请求。场景、角色和页面约束针对整条用例，
  // operations 数组则保留操作行的先后顺序。
  return {
    project_id: props.projectId,
    name: name.value.trim(),
    description: description.value,
    scenario: scenario.value,
    page_id: loginOnly.value ? undefined : page.value,
    role_key: loginOnly.value || autoLogin.value ? role.value : undefined,
    auto_login: loginOnly.value || autoLogin.value,
    auto_wait: autoWait.value,
    auto_navigate: !loginOnly.value && navigate.value,
    mode: mode.value,
    query_trigger: trigger.value,
    confirm_scope: confirmScope.value,
    ...Object.fromEntries(
      fields.value.map(([key]) => [key, buttons.value[key] || undefined]),
    ),
    operations: loginOnly.value ? [] : actions.value.map(operation),
    assertions,
  };
}
// endregion

// region 测试用例 · 用例预览与正式保存
// 自动生成测试步骤与用例时，首次请求返回可编辑的预览。确认保存时重新读取编辑器里的步骤和顺序。
async function submit() {
  if (busy.value) return;
  error.value = "";
  busy.value = true;
  try {
    if (!draft.value) {
      // 拿到预览立即返回，给用户机会检查自动补出的登录、等待、提交和断言。
      draft.value = await api("post", "/steps/generate-case", request());
      return;
    }

    // 用户可能已删除或移动预览中的步骤。draftRows 会先验证当前内容，
    // 不满足条件时到此停止。
    const steps = editor.value?.draftRows();
    if (!steps) return;
    // 保存时基础信息来自预览，步骤来自编辑器当前草稿，所以用户的调整不会被初始生成结果覆盖。
    const { scenario, name, description, mutates } = draft.value;

    // 将用例资料和步骤一起发给后端，避免出现只创建了名称、步骤却保存失败的半成品。
    const row = await api("post", "/test-cases/from-generated", {
      project_id: props.projectId,
      scenario,
      name,
      description,
      mutates,
      steps,
    });
    ElMessage.success("用例与步骤已保存");
    emit("saved", row);
  } catch (e) {
    error.value =
      e instanceof Error && !("response" in e) ? e.message : errorMessage(e);
  } finally {
    // 成功、失败和提前 return 都会进入 finally。必须清除忙碌状态，
    // 用户才能继续调整或保存。
    busy.value = false;
  }
}
// endregion
</script>
<template>
  <el-dialog
    :model-value="true"
    title="自动生成用例"
    :width="draft ? 'min(1220px,96vw)' : 'min(960px,96vw)'"
    top="4vh"
    append-to-body
    :close-on-click-modal="false"
    :before-close="close"
  >
    <div class="generator" v-loading="busy">
      <div v-if="draft">
        <h3>{{ draft.name }}</h3>
        <p class="muted">
          初始生成 {{ draft.summary.total }} 步，其中规则补充
          {{ draft.summary.auto_steps }}
          步。可直接调整以下步骤，保存后加入用例库。
        </p>
        <el-alert
          v-for="w in draft.warnings"
          :key="w.code + w.message"
          :title="w.message"
          type="warning"
          :closable="false"
        />
        <StepEditor
          ref="editor"
          :draft="draft"
          :project-id="projectId"
          :roles="roles"
          :elements="elements"
          :secrets="secrets"
          :pages="pages"
          :states="states"
        />
      </div>
      <el-form v-else label-position="top" @submit.prevent>
        <el-radio-group v-model="scenario"
          ><el-radio-button
            v-for="(title, key) in scenarios"
            :key="key"
            :value="key"
            >{{ title }}</el-radio-button
          ></el-radio-group
        >
        <div class="grid">
          <el-form-item label="用例名称" required
            ><el-input
              v-model="name"
              maxlength="120"
              placeholder="填写业务场景与验证目标"
          /></el-form-item>
          <el-form-item label="用例说明"
            ><el-input
              v-model="description"
              maxlength="2000"
              placeholder="前置条件或业务说明（可选）"
          /></el-form-item>
          <el-form-item v-if="loginOnly || autoLogin" label="登录角色" required
            ><el-select v-model="role" filterable placeholder="请选择已绑定角色"
              ><el-option
                v-for="r in roles"
                :key="r"
                :label="roleNames[r] ? roleNames[r] + ' · ' + r : r"
                :value="r" /></el-select
          ></el-form-item>
          <el-form-item v-if="!loginOnly" label="目标页面" required
            ><el-select v-model="page" filterable
              ><el-option
                v-for="p in targetPages"
                :key="p.id"
                :value="p.id"
                :label="menuName(p)" /></el-select
          ></el-form-item>
        </div>
        <div v-if="!loginOnly" class="checks">
          <el-checkbox v-model="autoLogin">自动登录</el-checkbox
          ><el-checkbox v-model="navigate">打开目标页面</el-checkbox
          ><el-checkbox v-model="autoWait">自动等待</el-checkbox
          ><el-checkbox v-model="crossPage">跨页面编排</el-checkbox>
        </div>
        <div v-if="!loginOnly" class="grid">
          <el-form-item v-if="scenario === 'QUERY'" label="查询方式"
            ><el-select v-model="trigger"
              ><el-option label="点击按钮查询" value="button" /><el-option
                label="页面自动查询"
                value="auto" /></el-select
          ></el-form-item>
          <el-form-item v-if="scenario === 'FORM'" label="提交模式"
            ><el-select v-model="mode"
              ><el-option label="正常提交" value="submit" /><el-option
                label="异常校验"
                value="validation" /></el-select
          ></el-form-item>
          <el-form-item
            v-for="[key, title] in fields"
            :key="key"
            :label="title"
          >
            <el-select
              v-model="buttons[key]"
              clearable
              filterable
              placeholder="选择页面元素"
            >
              <el-option
                v-for="e in allowed(
                  key === 'target_element_id' ? 'ASSERT' : 'CLICK',
                )"
                :key="e.id"
                :value="e.id"
                :label="label(e)"
              /> </el-select
          ></el-form-item>
          <el-form-item
            v-if="scenario === 'DELETE' && buttons.confirm_element_id"
            label="确认按钮位置"
            ><el-select v-model="confirmScope"
              ><el-option
                v-for="(title, k) in scopes"
                :key="k"
                :value="k"
                :label="title" /></el-select
          ></el-form-item>
        </div>
        <template v-if="!loginOnly">
          <div class="head">
            <b>操作与测试数据</b
            ><el-button @click="addAction">添加操作</el-button>
          </div>
          <p v-if="!actions.length" class="muted">
            按顺序添加输入、选择或点击操作。上面选过的按钮将自动生成点击步骤。
          </p>
          <div v-for="(row, i) in actions" :key="row.key" class="line action">
            <el-select
              v-model="row.id"
              filterable
              placeholder="目标元素"
              @change="selectAction(row)"
            >
              <el-option
                v-for="e in candidates.filter((e) => options(e.id).length)"
                :key="e.id"
                :value="e.id"
                :label="label(e)"
              />
            </el-select>
            <el-select
              v-model="row.code"
              placeholder="操作"
              @change="row.value = ''"
              ><el-option
                v-for="code in options(row.id)"
                :key="code"
                :value="code"
                :label="
                  code === 'CLICK' && element(row.id)?.business?.checkbox
                    ? '设置勾选状态'
                    : actionLabels[code]
                "
            /></el-select>
            <el-select
              v-if="row.code === 'INPUT' && element(row.id)?.sensitive"
              v-model="row.value"
              placeholder="选择凭据"
              ><el-option
                v-for="s in secrets.filter((s) => s.enabled)"
                :key="s.id"
                :value="s.name"
                :label="s.name"
            /></el-select>
            <el-select
              v-else-if="row.code === 'WAIT'"
              v-model="row.value"
              placeholder="等待可见"
              ><el-option value="visible" label="等待可见" /><el-option
                value="hidden"
                label="等待隐藏"
            /></el-select>
            <el-select
              v-else-if="
                row.code === 'CLICK' && element(row.id)?.business?.checkbox
              "
              v-model="row.value"
            >
              <el-option value="checked" label="勾选" /><el-option
                value="unchecked"
                label="取消勾选"
              />
            </el-select>
            <el-select
              v-else-if="
                row.code === 'SELECT' &&
                element(row.id)?.business?.choices?.length
              "
              v-model="row.value"
              placeholder="选择选项"
              filterable
            >
              <el-option
                v-for="v in element(row.id).business.choices"
                :key="v"
                :value="v"
                :label="v"
              />
            </el-select>
            <div
              v-else-if="
                row.code === 'SELECT' && element(row.id)?.business?.remote
              "
            >
              <el-input v-model="row.query" placeholder="搜索词" /><el-input
                v-model="row.value"
                placeholder="完整选项名称"
              />
            </div>
            <el-input
              v-else-if="['INPUT', 'SELECT'].includes(row.code)"
              v-model="row.value"
              :placeholder="row.code === 'INPUT' ? '测试数据' : '选项文本'"
            />
            <span v-else class="muted">无需填值</span>
            <el-popover trigger="click" width="220"
              ><template #reference><el-button text>位置</el-button></template>
              <p>操作所在区域</p>
              <el-select v-model="row.scope"
                ><el-option
                  v-for="(title, k) in scopes"
                  :key="k"
                  :value="k"
                  :label="title"
              /></el-select>
              <p>进入此操作的方式</p>
              <el-select v-model="row.transition"
                ><el-option label="留在当前页面" value="stay" /><el-option
                  label="上一步已自然跳转"
                  value="jump" /><el-option
                  label="打开元素所属页面"
                  value="open" /></el-select
            ></el-popover>
            <div class="tools">
              <el-button
                text
                :disabled="i === 0"
                aria-label="上移"
                @click="shift(i, -1)"
                >↑</el-button
              ><el-button
                text
                :disabled="i === actions.length - 1"
                aria-label="下移"
                @click="shift(i, 1)"
                >↓</el-button
              ><el-button text type="danger" @click="actions.splice(i, 1)"
                >移除</el-button
              >
            </div>
          </div></template
        >
        <div class="head">
          <b>期望结果</b><el-button @click="addCheck">添加断言</el-button>
        </div>
        <p v-if="!results.length" class="muted">
          {{
            loginOnly
              ? "登录步骤会自动验证登录结果。"
              : scenario === "DELETE"
                ? "自动检查删除前目标存在、删除后目标消失。"
                : "添加断言后，选择表格中的目标记录，或检查页面上的具体控件。"
          }}
        </p>
        <p v-if="page && !allowed('ASSERT').length" class="muted">
          当前页面还没有可检查的表格或控件。请在资源库登记元素并允许断言。
        </p>
        <section class="expectation" v-for="(r, i) in results" :key="r.key">
          <div class="line result">
            <el-select
              v-model="r.id"
              filterable
              placeholder="选择表格或页面控件"
              @change="changeTarget(r)"
              :disabled="r.kind === 'url_contains'"
            >
              <el-option-group
                v-for="g in assertionGroups"
                :key="g.title"
                :label="g.title"
              >
                <el-option
                  v-for="e in g.items"
                  :key="e.id"
                  :label="e.page_id === page ? e.name : label(e)"
                  :value="e.id"
                />
              </el-option-group>
            </el-select>
            <el-select v-if="isTable(r)" v-model="r.kind">
              <el-option value="fields" label="核对同一行字段" />
              <el-option value="row_exists" label="记录唯一存在" />
              <el-option value="row_missing" label="记录不存在" />
              <el-option value="row_count" label="当前页行数等于" />
            </el-select>
            <el-select v-else v-model="r.kind">
              <el-option
                v-for="(title, key) in checks"
                :key="key"
                :label="title"
                :value="key"
              />
            </el-select>
            <span v-if="isTable(r) && r.kind !== 'row_count'" class="muted"
              >仅检查当前页的记录</span
            >
            <span
              v-else-if="['hidden', 'visible'].includes(r.kind)"
              class="muted"
              >无需填值</span
            >
            <el-input v-else v-model="r.value" placeholder="期望值" />
            <el-button text type="danger" @click="results.splice(i, 1)"
              >移除</el-button
            >
          </div>
          <template v-if="isTable(r) && r.kind !== 'row_count'">
            <div class="line record">
              <b>定位记录</b>
              <el-select v-model="r.key_field" placeholder="唯一标识列">
                <el-option
                  v-for="col in columns(r.id)"
                  :key="col"
                  :value="col"
                />
              </el-select>
              <span>等于</span>
              <el-input
                v-model="r.key_value"
                :placeholder="'填写' + (r.key_field || '唯一标识')"
              />
            </div>
            <template v-if="r.kind === 'fields'">
              <div class="line result" v-for="(field, j) in r.fields" :key="j">
                <el-select
                  v-model="field.column"
                  filterable
                  placeholder="选择检查字段"
                >
                  <el-option
                    v-for="col in columns(r.id)"
                    :key="col"
                    :value="col"
                  />
                </el-select>
                <el-select v-model="field.kind"
                  ><el-option label="等于" value="cell_equals" /><el-option
                    label="包含"
                    value="cell_contains"
                /></el-select>
                <el-input v-model="field.value" placeholder="期望值" />
                <el-button text type="danger" @click="r.fields.splice(j, 1)"
                  >移除</el-button
                >
              </div>
              <el-button link type="primary" class="more" @click="addField(r)"
                >＋ 添加同一行的检查字段</el-button
              >
            </template>
          </template>
        </section>
      </el-form>
    </div>
    <template #footer>
      <el-alert
        v-if="error"
        type="error"
        :title="error"
        :closable="false"
        style="margin-bottom: 10px; text-align: left"
      />
      <el-button :disabled="busy" @click="draft ? back() : close()">{{
        draft ? "返回配置" : "取消"
      }}</el-button>
      <el-button type="primary" :loading="busy" @click="submit">{{
        draft ? "确认保存用例" : "生成并预览"
      }}</el-button>
    </template></el-dialog
  >
</template>
<style scoped>
.generator {
  max-height: 68vh;
  overflow: auto;
  padding: 0 12px 8px 2px;
}
.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: 18px;
  margin-top: 14px;
}
.grid :deep(.el-form-item) {
  margin-bottom: 10px;
}
.grid :deep(.el-form-item__label) {
  margin-bottom: 5px;
}
.checks {
  background: var(--el-fill-color-light);
  padding: 4px 12px;
  border-radius: 6px;
}
.head {
  border-top: 1px solid var(--el-border-color-light);
  margin: 14px 0 8px;
  padding-top: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.line {
  display: grid;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}
.action {
  grid-template-columns: minmax(180px, 1.4fr) 145px minmax(135px, 1fr) 52px auto;
}
.result {
  grid-template-columns: minmax(180px, 1.2fr) 175px minmax(135px, 1fr) auto;
}
.expectation {
  margin-top: 10px;
  padding: 8px 14px 14px;
  background: var(--el-fill-color-lighter);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
}
.record {
  grid-template-columns: auto 1fr auto 1.5fr;
  padding: 12px 0;
  border-bottom: 1px solid var(--el-border-color-light);
}
.more {
  margin-top: 14px;
}
.tools {
  display: flex;
}
.tools .el-button {
  margin: 0;
  padding: 8px;
}
@media (max-width: 740px) {
  .grid,
  .line {
    grid-template-columns: minmax(0, 1fr);
  }
  .line {
    padding: 12px;
    background: var(--el-fill-color-light);
  }
}
</style>
