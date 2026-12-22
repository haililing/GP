<script setup lang="ts">
/**
 * 关键字驱动测试步骤编排器组件（StepEditor.vue）。
 *
 * 职责概述：
 * 1. 维护测试用例、前置准备模板或自动生成草稿的步骤序列，支持按连续业务板块（Section）折叠展示、上下移动与跨板块拖拽重排。
 * 2. 基于关键字目录的 JSON Schema 动态渲染右侧参数编辑表单，自动按页面过滤目标元素、按项目角色渲染登录下拉，并实时执行客户端参数预校验（problemOf）。
 * 3. 支持步骤保存（先调 /steps/validate 校验再落库）、模板展开插入及单步即时试运行（probe）。
 */

import { computed, ref, useId, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, all, errorMessage } from "../api";
import {
  branchOf,
  defaultsFor,
  discriminator,
  fieldLabel,
  fieldsOf,
  needsElement,
  summarize,
} from "../schema";
import KeywordHelp from "./KeywordHelp.vue";
import { assertionTarget } from "../assertionTarget";

const props = defineProps<{
  readonly?: boolean;
  caseId?: number;
  draft?: { steps: any[]; step_meta: { origin: string; note: string }[] };
  template?: any;
  projectId: number;
  elements: any[];
  states: any[];
  secrets: any[];
  pages?: any[];
  /** 只接受 role_key；即使调用方传整行 RoleBinding，也不能把 secret_name 带进编辑器。 */
  roles?: Array<string | { role_key?: string }>;
  /** 工作台可编辑步骤时才有元素库可开；模板编辑器没有这个抽屉，所以默认不开。 */
  canOpenLibrary?: boolean;
}>();

const emit = defineEmits<{
  (e: "probe", payload: any): void;
  (e: "library"): void;
  (e: "steps-saved", caseId: number, enabledCount: number): void;
}>();

// 只读不是"把按钮藏起来"：拖拽、快捷键、残留的调用都可能绕过来，
// 每个真会改动 steps 的入口都先问一次。
function blocked() {
  if (!props.readonly) return false;
  ElMessage.warning("管理员只读：用例由测试人员维护");
  return true;
}

// region 测试用例 · 步骤草稿与未保存状态
const steps = ref<any[]>([]);
const catalog = ref<any[]>([]);
const busy = ref(false);
const helpOpen = ref(false);
const editing = ref(-1);

// editing 表示数组位置，从 0 开始。界面上的步骤序号从 1 开始。
// activeStep 才是右侧表单正在操作的对象。
const activeStep = computed(() => steps.value[editing.value]);
const phaseListId = useId();
const templates = ref<any[]>([]);
const chosenTemplate = ref<number>();
const insertAfter = ref<number | undefined>();
const dragFrom = ref<number | null>(null);
const probeBusy = ref(false);
const probeResult = ref<any>(null);
const probeOpen = ref(false);
const templateMeta = ref<any>(null);
const savedHint = ref(false);

// 两个计数器分别跟踪“现在编辑到了哪一版”和“服务器确认保存了哪一版”。
// 只用一个布尔值会漏掉保存期间继续输入的情况。
const editRevision = ref(0);
const savedRevision = ref(0);
// 当前编辑版本与上次成功保存的版本不同，就需要在离开时提醒用户。
const dirty = computed(() => editRevision.value !== savedRevision.value);
// 向导读取草稿前重新编号并预检。返回当前编辑结果，正式写入由向导确认后发起。
function draftRows() {
  if (!props.draft) return;
  renumber();

  // 若存在未通过客户端预校验的步骤，自动聚焦至首个异常步骤并提示具体原因。
  const index = stepProblems.value.findIndex(Boolean);
  if (index >= 0) {
    selectStep(index);
    ElMessage.warning(stepProblems.value[index]!);
    return;
  }
  if (!steps.value.some((step) => step.enabled)) {
    ElMessage.warning("请至少启用一个步骤");
    return;
  }
  return stepsForSave();
}
defineExpose({ dirty, draftRows });
// 生成来源标注只帮助用户理解步骤由来，不能当成执行引擎的参数。
const origins: Record<string, string> = {
  USER: "手动配置",
  AUTO_LOGIN: "自动登录",
  AUTO_NAV: "自动导航",
  AUTO_WAIT: "自动等待",
  AUTO_ASSERT: "自动断言",
  SCENARIO: "场景规则",
};
// load()/renumber() 是程序性写 steps，不能把它们当成用户又改了一步
let quietCount = 0;

// 把资源数组按编号或标识建成查找表。步骤只存元素编号，显示名称和所属页面时再查表。
const elementsById = computed(() =>
  Object.fromEntries((props.elements || []).map((item: any) => [item.id, item])),
);
const pagesByKey = computed(() =>
  Object.fromEntries((props.pages || []).map((item: any) => [item.page_key, item])),
);
const keywordByCode = computed(() =>
  Object.fromEntries(catalog.value.map((item: any) => [item.code, item])),
);

/** 会话名：同名步骤共用一个 browser context（同一份登录态），不同名就是不同的人。
 *  候选来自本用例已有的值——老用例不会凭空多出一个会话，新会话手输即可（执行时自动创建）。 */
const SESSION_PATTERN = /^[a-z][a-z0-9_]{0,15}$/;
const sessionNames = computed(() => {
  const names = new Set<string>(["default"]);
  for (const step of steps.value) if (step.session) names.add(step.session);
  return [...names];
});

/** 板块：一条完整链路的业务阶段（申请 / 审批 / 交接 / 归还 / 验收）。
 *
 *  为什么要在编辑器里分组：一条链路几十步，平铺时"第 23 步在哪个阶段"只能靠人记；
 *  报告也按板块聚合，编辑视图和报告视图长得一样，人才对得上号。
 *  顺序仍由 step_no 决定——板块只是标签，后端会拒绝"同一板块拆成两段"。 */
const collapsed = ref<Record<string, boolean>>({});
// endregion

// region 测试用例 · 板块划分、重命名与拖动排序
// 按连续步骤组织板块，便于整体浏览。真正执行时仍按步骤序号处理。
const blocks = computed(() => {
  const out: {
    key: string;
    name: string | null;
    items: { step: any; index: number }[];
  }[] = [];

  // 同名板块可能出现在不同位置。occurrences 统计已出现的次数，
  // 避免折叠一个板块时影响另一个。
  const occurrences = new Map<string | null, number>();
  steps.value.forEach((step, index) => {
    const name = (step.section || "").trim() || null;
    const last = out[out.length - 1];

    // 只和上一个板块比较，连续同名的步骤才归在一起。
    // 按名称全局合并会使列表顺序和实际执行顺序不同。
    if (!last || last.name !== name) {
      const occurrence = (occurrences.get(name) || 0) + 1;
      occurrences.set(name, occurrence);
      out.push({ key: JSON.stringify([name, occurrence]), name, items: [] });
    }
    out[out.length - 1].items.push({ step, index });
  });
  return out;
});

const sectionNames = computed(() => {
  const names = new Set<string>();
  for (const step of steps.value) if (step.section) names.add(step.section);
  return [...names];
});

const activeBlock = computed(() =>
  blocks.value.find((block) => block.items.some(({ index }) => index === editing.value)),
);

function selectStep(index: number) {
  editing.value = index;
  syncElementPage();
}

function revealStep(index: number) {
  selectStep(index);
  if (activeBlock.value) collapsed.value[activeBlock.value.key] = false;
}

function blockProblems(block: { items: { index: number }[] }) {
  return block.items.filter(({ index }) => stepProblems.value[index]).length;
}

async function renameBlock(block: { name: string | null; items: { step: any }[] }) {
  if (blocked()) return;
  if (!block.name) return ElMessage.warning("「未分板块」没有名字可改；在步骤里填一个板块名即可");
  try {
    const { value } = await ElMessageBox.prompt("板块名（同板块的步骤必须连续）", "重命名板块", {
      inputValue: block.name,
      inputPattern: /^.{1,60}$/,
      inputErrorMessage: "1–60 个字符",
    });
    const next = (value || "").trim();
    if (!next || next === block.name) return;
    // 整块改名：只改这一段，别处同名（理论上不会有，后端禁止拆段）不动
    block.items.forEach((row) => (row.step.section = next));
  } catch {
    /* 取消 */
  }
}

/** 拖到哪一段里，就属于那一段的板块。
 *
 *  判据用"和邻居比"，不用 index 推断：上下移与拖放的下标语义不同（拖放到 N 是插到 N 之前，
 *  上下移是交换），按 index 写会在大方向对、小边界错，而这类错只在跨板块时暴露。
 *  规则：这一行的板块与前后邻居都不同，就并进前一行所在的板块（没有前一行就并进后一行）。
 */

// 移动到边界时先看前后相邻步骤。仍与原板块相邻就保留归属，否则根据落点更新板块名。
function reconcileSection(index: number) {
  const step = steps.value[index];
  if (!step) return;
  const norm = (row: any) => (row?.section || "").toString().trim() || null;
  const mine = norm(step);
  const prev = steps.value[index - 1];
  const next = steps.value[index + 1];
  if (prev && norm(prev) === mine) return;
  if (next && norm(next) === mine) return;
  const anchor = prev || next;
  if (!anchor) return;
  step.section = norm(anchor);
}

// 拖动改变数组位置，之后要让显示顺序和保存的步骤编号保持一致。
function move(index: number, by: number) {
  if (blocked()) return;
  const target = index + by;

  // 下标小于零或等于数组长度都表示移出了列表，必须在修改数组之前退出。
  if (target < 0 || target >= steps.value.length) return;
  const rows = steps.value.slice();
  [rows[index], rows[target]] = [rows[target], rows[index]];
  steps.value = rows;
  reconcileSection(target);
  if (editing.value === index) revealStep(target);
  else if (editing.value === target) revealStep(index);
  renumber();
}

function dragStart(index: number) {
  if (blocked()) return;
  dragFrom.value = index;
}
// 拖动后同时更新所属板块、当前选中行和步骤编号，保持界面顺序与提交顺序一致。
function drop(index: number) {
  if (blocked()) return;
  const from = dragFrom.value;
  dragFrom.value = null;
  if (from === null || from === index) return;
  const rows = steps.value.slice();

  // 将被拖拽的步骤连同其元素、参数和前后置状态整体移至目标位置，并根据相邻步骤对齐板块归属。
  const [moved] = rows.splice(from, 1);
  rows.splice(index, 0, moved);
  steps.value = rows;
  reconcileSection(index);
  revealStep(index);
  renumber();
}
// endregion

// region 关键字管理 · 关键字参数表单与元素选择
const activeCode = computed(() => activeStep.value?.keyword_code || "");
// 当前关键字决定参数结构。等待、断言等还有多种条件，需要进一步选分支。
const activeSchema = computed(() => keywordByCode.value[activeCode.value]?.schema || {});

// activeDisc 指出哪个字段决定参数分支。
// 例如把断言条件从“文本包含”改为“可见”，需要填写的字段就变了。
const activeDisc = computed(() => discriminator(activeCode.value, activeSchema.value));
const activeFields = computed(() => {
  const step = activeStep.value;
  if (!step) return [];

  // 存在分支时只取当前选择对应的结构，否则直接用整个关键字定义。
  // fieldsOf 再把结构转换成表单能逐项渲染的字段。
  const branch = activeDisc.value
    ? branchSchema(activeCode.value, step.params)
    : activeSchema.value;
  return fieldsOf(branch || {}, activeDisc.value?.name);
});
const activeSources = computed(() => keywordByCode.value[activeCode.value]?.help?.elements || "");

/** 下拉里只改“看得见的字”：值仍是关键字编码，保存、校验、已有步骤都认编码。
 *  没有映射的动作（自定义关键字）继续显示编码，照样能选。 */
const KEYWORD_LABELS: Record<string, string> = {
  OPEN_PAGE: "打开页面",
  LOGIN: "登录",
  CLICK: "点击",
  INPUT: "输入文本",
  SELECT: "选择选项",
  WAIT: "等待",
  ASSERT: "检查结果",
};

function keywordLabel(code: string) {
  return KEYWORD_LABELS[code] || code;
}

const ASSERT_CONDITIONS: Record<string, string> = {
  visible: "元素可见",
  hidden: "元素不可见",
  text_equals: "文本等于",
  text_contains: "文本包含",
  value_equals: "输入值等于",
  url_contains: "地址包含",
  text_matches: "文本匹配正则",
  number_equals: "数值等于",
  number_between: "数值在区间内",
  count_equals: "匹配数量等于",
  count_between: "匹配数量在区间内",
};

function assertionValue(value: unknown): string {
  if (typeof value === "number") return String(value);
  if (typeof value === "string" && value) return `「${value}」`;
  if (value && typeof value === "object") {
    if ("term" in value && value.term) return `术语「${value.term}」`;
    if ("secret_ref" in value && value.secret_ref) return `凭据「${value.secret_ref}」`;
  }
  return "待填写";
}

function describeAssertion(step: any) {
  const { kind, expected, pattern, min, max, tolerance } = step.params;
  const target =
    kind === "url_contains"
      ? "当前页面地址"
      : assertionTarget(elementsById.value[step.element_id]) ||
        (step.element_id ? `元素 #${step.element_id}` : "请选择目标元素");
  if (kind === "row_count") return {target, result: `当前页共 ${expected} 行`};
  if (["cell_contains","cell_equals","row_exists","row_missing"].includes(kind)){
    const {key_field,key_value,column}=step.params;
    return {target: `${target} · ${key_field} = ${key_value}`, result:
      kind==="row_exists"?"记录唯一存在":kind==="row_missing"?"记录不存在":
        `${column} ${kind==="cell_equals"?"等于":"包含"}「${expected}」`};
  }
  const condition = ASSERT_CONDITIONS[kind] || "请选择检查方式";
  if (kind === "number_between" || kind === "count_between") {
    return {
      target,
      result: `${kind === "count_between" ? "匹配数量" : "数值"}介于 ${assertionValue(min)} 和 ${assertionValue(max)} 之间`,
    };
  }
  if (kind === "text_matches") return { target, result: `${condition} ${assertionValue(pattern)}` };
  if (kind === "url_contains") return { target, result: `包含${assertionValue(expected)}` };
  if (kind === "visible" || kind === "hidden" || !ASSERT_CONDITIONS[kind])
    return { target, result: condition };
  const range = kind === "number_equals" && tolerance ? `（允许误差 ${tolerance}）` : "";
  return { target, result: `${condition} ${assertionValue(expected)}${range}` };
}

const activeAssertion = computed(() =>
  activeCode.value === "ASSERT" ? describeAssertion(activeStep.value) : null,
);

// 把关键字代码和参数翻译成步骤列表里的可读描述，便于快速核对业务意图。
function stepSummary(step: any) {
  if (step.keyword_code === "OPEN_PAGE") {
    const page = pagesByKey.value[step.params.page];
    const login = steps.value.slice(0,steps.value.indexOf(step)).reverse()
      .find(s => s.enabled !== false && s.keyword_code === "LOGIN" && (s.session||"default")===(step.session||"default"));
    const menu = page?.menu_labels?.[login?.params.role];
    if (menu) return `打开「${menu}」`;
  }
  if (step.keyword_code !== "ASSERT") return summarize(step, elementsById.value, pagesByKey.value);
  const { target, result } = describeAssertion(step);
  return `检查「${target}」 · ${result}`;
}

/** 按"某个关键字 + 某组参数"取分支。与编辑态无关——列表里每一行都要能算。 */
// 关键字管理 · 选择当前参数结构
// 同一关键字可以有多组参数。先确定当前分支，例如 WAIT 的固定时长与元素可见性需要不同字段。
function branchSchema(code: string, params: any) {
  const schema = keywordByCode.value[code]?.schema || {};
  const disc = discriminator(code, schema);
  if (!disc) return schema;
  return branchOf(schema, disc, params?.[disc.name]);
}

// 页面筛选只影响候选元素列表。保存时仍以 element_id 引用目标，避免显示名称变化影响关联。
const elementPageId = ref<number | null>(null);
const pageChoices = computed(() =>
  (props.pages || []).filter((item: any) => item.enabled !== false),
);
const canFilterByPage = computed(() => pageChoices.value.length > 0);

/** 打开页面的页面键是历史数据的一部分：页面被停用/改名/移出列表后，
 *  下拉里仍要留一个同名选项，否则 el-select 显示为空，用户一保存就把页面弄丢了。 */
const activePageKey = computed(() => {
  const key = activeStep.value?.params?.page;
  return typeof key === "string" ? key : "";
});
const pageOptions = computed(() => {
  const list = pageChoices.value;
  const key = activePageKey.value;
  if (!key || list.some((item: any) => item.page_key === key)) return list;
  const known = (props.pages || []).find((item: any) => item.page_key === key);
  return [...list, known ? { ...known, disabled: true } : { page_key: key, name: key }];
});
const canChoosePage = computed(() => activeCode.value === "OPEN_PAGE" && canFilterByPage.value);

/** 登录角色只认 role_key：候选里不带账号、密码或 secret_name。 */
// 这里选的是被测网站的登录身份，与平台用户管理中的角色不同。
const roleChoices = computed(() => {
  const keys = (props.roles || []).map((item: any) =>
    typeof item === "string" ? item : item?.role_key,
  );
  return Array.from(
    new Set(keys.filter((key: any): key is string => typeof key === "string" && key.length > 0)),
  );
});
const activeRoleKey = computed(() => {
  const key = activeStep.value?.params?.role;
  return typeof key === "string" ? key : "";
});
const roleOptions = computed(() => {
  const list = roleChoices.value;
  const key = activeRoleKey.value;
  if (!key || list.includes(key)) return list;
  return [...list, key];
});
const canChooseRole = computed(() => activeCode.value === "LOGIN" && roleChoices.value.length > 0);
// 界面元素 · 按所属页面筛选控件
// elementPageId 只影响候选列表。已有 element_id 仍保留在选项中，避免切换筛选条件时看不到原选择。
const elementChoices = computed(() => {
  const list = props.elements || [];
  if (!canFilterByPage.value || elementPageId.value === null) return list;
  const chosenId = activeStep.value?.element_id ?? null;
  const samePage = list.filter((item: any) => item.page_id === elementPageId.value);
  // 换筛选只换查找范围：已选元素仍要留在候选里（也还显示在下拉上），
  // 否则"筛到别的页面"会看起来像目标被悄悄清掉了。
  if (chosenId !== null && !samePage.some((item: any) => item.id === chosenId)) {
    const chosen = list.find((item: any) => item.id === chosenId);
    if (chosen) return [...samePage, chosen];
  }
  return samePage;
});
function syncElementPage() {
  const step = activeStep.value;
  const chosen = step?.element_id ? elementsById.value[step.element_id] : null;
  elementPageId.value = chosen?.page_id ?? null;
}
function changeElementPage(value: number | string) {
  elementPageId.value = value ? Number(value) : null;
}

const selectableKeywords = computed(() => {
  const step = steps.value[editing.value];
  const element = step?.element_id ? elementsById.value[step.element_id] : null;
  if (!element) return catalog.value;
  const allowed: string[] = element.allowed_actions || [];
  return catalog.value.filter(
    (item: any) => allowed.includes(item.code) || !needsElement(item.code, {}),
  );
});

/** 关键字按"要做什么"分组。
 *
 *  20 个关键字平铺时，第一次用的人面对的是一个字母序列表：OPEN / OPEN_PAGE / LOGIN 三个
 *  长得都像"打开"，ASSERT 与 ASSERT_DB 的区别要读说明才知道。分组不是装饰，是让人
 *  先想到动作、再找到关键字。新关键字不在任何组里时会落到「其它」，不会消失。
 */
const KEYWORD_GROUPS: { label: string; hint: string; codes: string[] }[] = [
  {
    label: "打开与登录",
    hint: "进入某个页面 / 换一个身份",
    codes: ["LOGIN", "OPEN_PAGE", "OPEN", "FRAME"],
  },
  {
    label: "输入与点击",
    hint: "填入、选择、点击、上传、悬停、滚动",
    codes: ["INPUT", "SELECT", "CLICK", "UPLOAD", "HOVER", "SCROLL"],
  },
  {
    label: "等待与断言（界面）",
    hint: "等条件成立，或断言界面上的结果",
    codes: ["WAIT", "WAIT_NETWORK", "ASSERT"],
  },
  {
    label: "取值与作用域",
    hint: "从页面取变量 / 进入弹窗、抽屉、表格行",
    codes: ["EXTRACT", "SCOPE"],
  },
  {
    label: "接口",
    hint: "直接发请求并断言响应",
    codes: ["REQUEST", "ASSERT_RESPONSE", "REPEAT_REQUEST"],
  },
  {
    label: "数据库",
    hint: "挑一行真实数据 / 断言库里变成了什么",
    codes: ["ASSERT_DB", "PICK_DATA"],
  },
];

const groupedKeywords = computed(() => {
  const allowed = new Map(selectableKeywords.value.map((item: any) => [item.code, item]));
  const used = new Set<string>();
  const groups = KEYWORD_GROUPS.map((group) => {
    const items = group.codes.map((code) => allowed.get(code)).filter(Boolean) as any[];
    items.forEach((item) => used.add(item.code));
    return { label: group.label, hint: group.hint, items };
  }).filter((group) => group.items.length);
  const rest = [...allowed.values()].filter((item: any) => !used.has(item.code));
  if (rest.length) groups.push({ label: "其它", hint: "未归类的关键字", items: rest });
  return groups;
});

function emptyStep(code = "CLICK"): any {
  const schema = keywordByCode.value[code]?.schema || {};
  const last = steps.value[steps.value.length - 1];
  return {
    step_no: steps.value.length + 1,
    keyword_code: code,
    session: last?.session || "default",
    // 新步骤默认落进最后那个板块：追加步骤是最常见的动作，
    // 默认"未分板块"会让一条链路每次加步骤都要重选一次。
    section: (last?.section || "").trim() || null,
    element_id: null,
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
    enabled: true,
    params: defaultsFor(schema, code),
  };
}
// endregion

// region 测试用例 · 载入步骤与修订号
function setSteps(rows: any[]) {
  // quietCount 临时暂停对用户编辑的计数。加载服务器返回的步骤也会触发监听，
  // 但它不应该弹出放弃修改提示。
  quietCount += 1;
  try {
    steps.value = rows.map((row) => ({ ...row, params: row.params || {} }));
  } finally {
    quietCount -= 1;
  }
  if (!activeStep.value) selectStep(steps.value.length ? 0 : -1);
}

// 先区分草稿、用例和模板，再加载允许使用的操作。下面的 await 会暂停当前函数，
// 等待期间用户仍可能编辑表单。
// 区分用例、模板和生成预览三种来源，避免打开预览时意外覆盖编辑中的内容。
async function load() {
  try {
    // 目标可能是已有用例或模板。生成器的草稿直接来自父组件，不能用正式用例请求覆盖预览。
    const target = props.template
      ? `/step-templates/${props.template.id}`
      : `/test-cases/${props.caseId}/steps`;
    const payload = props.draft
      ? {
          steps: props.draft.steps.map((step, i) => ({
            ...step,
            params: JSON.parse(JSON.stringify(step.params)),
            generated: props.draft!.step_meta[i],
          })),
        }
      : await api("get", target);
    // 模板的元信息以服务端为准：保存时用服务端的 name/description，而不是可能过期的 props
    if (props.template) templateMeta.value = payload;
    // 等待服务器返回期间用户可能已经编辑过表单，不能不加判断地覆盖本地修改。
    if (!dirty.value) setSteps(payload.steps || []);
    const page = await api("get", "/keywords?page_size=100");
    const uiKeywords = [
      "OPEN",
      "OPEN_PAGE",
      "LOGIN",
      "CLICK",
      "INPUT",
      "SELECT",
      "WAIT",
      "ASSERT",
      "SCOPE",
      "SCROLL",
      "HOVER",
      "UPLOAD",
      "EXTRACT",
    ];

    // 普通编辑器和自动生成预览支持的关键字范围不同。这里还要排除管理员停用的操作。
    catalog.value = (page.items || []).filter(
      (item: any) => item.enabled && (!props.draft || uiKeywords.includes(item.code)),
    );
    if (!props.template && !props.draft) {
      templates.value = (await all(`/step-templates?project_id=${props.projectId}`)).filter(
        (item: any) => item.enabled,
      );
    }
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

// 需要深度监听，因为修改 step.params 中的某个值不会更换整个数组。
// 同步触发让 quietCount 能准确识别程序更新。
watch(
  steps,
  () => {
    if (quietCount) return;
    editRevision.value += 1;
    savedHint.value = false;
  },
  { deep: true, flush: "sync" },
);
watch(
  () => [props.caseId, props.template?.id],
  () => {
    savedHint.value = false;

    // 换到另一条用例时让两个版本号重新一致。递增可以让旧请求和新编辑对象保持不同版本。
    savedRevision.value = ++editRevision.value;
    selectStep(-1);
    collapsed.value = {};
    void load();
  },
  { immediate: true },
);
// endregion

// region 测试用例 · 步骤编辑、编号与参数来源
// 插入、复制和删除会改变位置，按当前顺序重新计算步骤号。
function renumber() {
  quietCount += 1;
  try {
    steps.value.forEach((step, index) => (step.step_no = index + 1));
  } finally {
    quietCount -= 1;
  }
}

function add() {
  if (blocked()) return;
  steps.value.push(emptyStep());
  revealStep(steps.value.length - 1);
}

function addBlock() {
  if (blocked()) return;
  const name = `新板块${sectionNames.value.length + 1}`;
  steps.value.push({ ...emptyStep(), section: name });
  revealStep(steps.value.length - 1);
}

function duplicate(index: number) {
  if (blocked()) return;
  const copy = JSON.parse(JSON.stringify(steps.value[index]));

  // 复制出来的是用户新增的操作，即使原步由系统自动补齐，副本也不继承生成来源。
  delete copy.generated;
  steps.value.splice(index + 1, 0, copy);
  revealStep(index + 1);
  renumber();
}

function remove(index: number) {
  if (blocked()) return;
  steps.value.splice(index, 1);
  revealStep(Math.min(index, steps.value.length - 1));
  renumber();
}

// 关键字管理 · 切换操作并重建参数
// 更换操作时重建对应参数，不能把上一种关键字的字段原样传给新操作。
function changeCode(code: string) {
  if (blocked()) return;
  const step = activeStep.value;
  if (!step) return;
  const old = step;

  // 先按照新关键字构造默认字段，再保留原来仍有意义的步骤信息。
  // 切换为点击操作时不该残留输入值。
  const fresh = emptyStep(code);
  Object.assign(step, {
    ...fresh,
    step_no: old.step_no,
    session: old.session || "default",
    section: old.section ?? null,
    element_id: needsElement(code, fresh.params) ? old.element_id : null,
    precondition_state_id: old.precondition_state_id,
    expected_state_id: old.expected_state_id,
    timeout_ms: old.timeout_ms,
    enabled: old.enabled,
  });
  syncElementPage();
}

function changeBranch(key: string) {
  if (blocked()) return;
  const step = activeStep.value;
  if (!step || !activeDisc.value) return;

  // 同一个 ASSERT 也有多个分支，例如“元素可见”无需填写文字，
  // 而“文本包含”需要期望值。
  const branch = branchOf(activeSchema.value, activeDisc.value, key);
  step.params = defaultsFor(branch || {}, activeCode.value);
  step.params[activeDisc.value.name] = key;
  if (!needsElement(activeCode.value, step.params)) step.element_id = null;
}

function setSource(step: any, field: any, sourceKey: string) {
  // 参数来源可能是直接输入的内容，也可能是对变量或凭据的引用。切换来源时数据结构也要变化。
  const current = step.params[field.name];
  if (sourceKey === "text") {
    step.params[field.name] = typeof current === "string" ? current : "";
  } else {
    const source = (field.sources || []).find((item: any) => item.key === sourceKey);
    step.params[field.name] = { [source?.prop || sourceKey]: "" };
  }
}

function sourceOf(field: any, value: any): string {
  if (typeof value === "string") return "text";
  const key = Object.keys(value || {})[0];
  return key || "text";
}

function sourceValue(value: any): string {
  if (typeof value === "string") return value;
  return Object.values(value || {})[0] as string;
}

function setSourceValue(step: any, field: any, text: string) {
  const current = step.params[field.name];
  if (typeof current === "string") step.params[field.name] = text;
  else {
    const key = Object.keys(current || {})[0] || "secret_ref";
    const source = (field.sources || []).find((item: any) => item.key === key || item.prop === key);
    step.params[field.name] = { [source?.prop || key]: text };
  }
}

/** 客户端预校验：把服务端会因为什么拒绝，提前显示在字段旁边。 */
// endregion

// region 测试用例 · 本地预检与用例保存
// 在发送请求前给出可定位到具体步骤的提示，服务端还会做完整校验。
function problemOf(step: any): string | null {
  if (!step) return null;
  if (!step.keyword_code) return "请选择关键字";
  if (step.session && !SESSION_PATTERN.test(step.session))
    return "会话名须以小写字母开头，只含小写字母/数字/下划线，最长 16 位";
  if (needsElement(step.keyword_code, step.params) && !step.element_id)
    return "这个关键字需要引用元素";

  // 用元素编号反查允许的操作。用户切换了目标元素后，旧关键字未必仍然适用。
  const element = step.element_id ? elementsById.value[step.element_id] : null;
  if (element && !(element.allowed_actions || []).includes(step.keyword_code))
    return `元素「${element.name}」不允许 ${step.keyword_code} 操作`;
  const schema = keywordByCode.value[step.keyword_code]?.schema || {};

  // disc 表示选择参数分支的字段，branch 是当前选中的那一组规则，
  // 只检查这组规则真正需要的值。
  const disc = discriminator(step.keyword_code, schema);
  const branch = branchSchema(step.keyword_code, step.params);
  for (const field of fieldsOf(branch || {}, disc?.name)) {
    if (!field.required) continue;
    const value = step.params?.[field.name];
    const empty =
      value === undefined ||
      value === null ||
      value === "" ||
      (Array.isArray(value) && value.length === 0) ||
      (typeof value === "object" && !Array.isArray(value) && !Object.values(value)[0]);
    if (empty) return `「${fieldLabel(field.name)}」不能为空`;
  }
  return null;
}

const stepProblems = computed(() => steps.value.map(problemOf));
const canSave = computed(() => steps.value.length > 0 && !stepProblems.value.some(Boolean));

// 测试用例 · 生成待保存的步骤列表
// 只取步骤请求所需的字段，复制 params，避免后续编辑影响本次提交的数据。
function stepsForSave() {
  return steps.value.map((step) => ({
    step_no: step.step_no,
    keyword_code: step.keyword_code,
    session: step.session,
    section: step.section,
    element_id: step.element_id,
    params: JSON.parse(JSON.stringify(step.params)),
    precondition_state_id: step.precondition_state_id,
    expected_state_id: step.expected_state_id,
    timeout_ms: step.timeout_ms,
    enabled: step.enabled,
  }));
}

// 保存请求返回前可能已发生新的编辑。只认本次提交的版本，避免覆盖更晚的输入。
function acceptSaved(rows: any[], revision: number, caseId?: number) {
  // 只更新本次请求代表的版本。若请求发出后用户又改了第 3 步，dirty 仍为真，
  // 旧响应不会覆盖新内容。
  savedRevision.value = revision;
  if (!dirty.value) setSteps(rows);
  if (caseId) emit("steps-saved", caseId, rows.filter((step) => step.enabled).length);
}

// 测试用例 · 预校验与持久化
// 第一次请求检查整组步骤并返回通过校验的内容。第二次按 caseId 写入，acceptSaved 据 revision 判断能否回填。
async function saveCaseSteps(caseId: number, rows: any[], revision: number) {
  // 使用服务端校验后的规范化步骤。新建用例走生成向导的确认接口。
  const generated = await api("post", `/steps/validate?project_id=${props.projectId}`, {
    steps: rows,
  });
  const saved = await api("put", `/test-cases/${caseId}/steps`, generated);
  acceptSaved(saved.steps, revision, caseId);
}

// 草稿由生成器统一保存，普通用例和模板则按各自的保存入口处理。
async function save(inline = false): Promise<boolean> {
  if (props.draft) return false;
  if (blocked() || busy.value) return false;
  if (inline) savedHint.value = false;
  renumber();
  const bad = steps.value.map(problemOf).find(Boolean);
  if (bad) {
    ElMessage.warning(bad);
    return false;
  }
  busy.value = true;

  // 发请求之前记住当时的版本和步骤数据，等响应回来再判断能否安全替换编辑器内容。
  const revision = editRevision.value;
  const rows = stepsForSave();
  try {
    // 模板只用于复用步骤，保存目标与正式用例不同，需根据编辑模式选择接口。
    if (props.template) {
      const meta = templateMeta.value || props.template;
      const saved = await api("patch", `/step-templates/${props.template.id}`, {
        project_id: props.projectId,
        name: meta.name,
        description: meta.description || "",
        enabled: meta.enabled ?? true,
        steps: rows,
      });
      templateMeta.value = saved;
      acceptSaved(saved.steps, revision);
    } else {
      await saveCaseSteps(props.caseId!, rows, revision);
    }
    if (inline && !props.template) savedHint.value = !dirty.value;
    else ElMessage.success("已保存");
    return true;
  } catch (e) {
    if (inline) savedHint.value = false;
    ElMessage.error(errorMessage(e));
    return false;
  } finally {
    busy.value = false;
  }
}
// endregion

// region 测试用例 · 步骤探测与应用模板
// 试运行到当前步骤，便于定位前面哪个动作没有准备好页面。
async function probe(index: number) {
  const { caseId } = props;

  // 试运行与正式保存各有状态。请求进行中禁止再次触发，避免前一次结果盖住后一次结果。
  if (props.readonly || !caseId || busy.value || probeBusy.value) return;
  probeBusy.value = true;
  try {
    const bad = stepBefore(index);
    if (bad) return ElMessage.warning(bad);
    if (!(await save())) return;
    probeResult.value = await api("post", `/test-cases/${caseId}/probe`, {
      step_no: index + 1,
    });
    probeOpen.value = true;
    emit("probe", probeResult.value);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    probeBusy.value = false;
  }
}

function stepBefore(index: number): string | null {
  for (let i = 0; i <= index; i += 1) {
    const problem = problemOf(steps.value[i]);
    if (problem) return `第 ${i + 1} 步：${problem}`;
  }
  return null;
}

async function applyTemplate() {
  if (blocked() || busy.value || !props.caseId) return;
  if (!chosenTemplate.value) return ElMessage.warning("请选择准备模板");
  const caseId = props.caseId;
  const templateId = chosenTemplate.value;
  const position = insertAfter.value ?? null;
  savedHint.value = false;
  busy.value = true;
  try {
    renumber();
    const revision = editRevision.value;
    await saveCaseSteps(caseId, stepsForSave(), revision);
    const applied = await api("post", `/step-templates/${templateId}/apply`, {
      case_id: caseId,
      insert_after: position,
    });
    acceptSaved(applied.steps, revision, caseId);
    ElMessage.success("已保存当前步骤并独立展开模板");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
// endregion
</script>

<template>
  <div class="step-editor">
    <div class="editor-toolbar">
      <span class="muted"
        >{{ blocks.length }} 个板块 · {{ steps.length }} 步</span
      >
      <div class="editor-actions">
        <el-button text @click="helpOpen = true">关键字帮助</el-button>
        <template v-if="!readonly">
          <el-button @click="addBlock">新建板块</el-button>
          <el-button @click="add">添加步骤</el-button>
          <el-button
            v-if="!draft"
            type="primary"
            :loading="busy"
            :disabled="!canSave"
            @click="save(true)"
          >
            校验并保存步骤
          </el-button>
          <span v-if="savedHint" class="saved-hint" role="status"
            >步骤已保存</span
          >
        </template>
      </div>
    </div>
    <details v-if="!template && !readonly && !draft" class="template-apply">
      <summary>从模板添加步骤</summary>
      <div class="template-controls">
        <el-select
          v-model="chosenTemplate"
          class="template-select"
          placeholder="选择准备模板"
          aria-label="准备模板"
        >
          <el-option
            v-for="t in templates"
            :key="t.id"
            :value="t.id"
            :label="t.name"
          />
        </el-select>
        <el-input-number
          v-model="insertAfter"
          :min="0"
          :max="steps.length"
          placeholder="留空追加"
          aria-label="插入位置"
        />
        <el-button
          :loading="busy"
          :disabled="!chosenTemplate"
          @click="applyTemplate"
        >
          保存并展开模板
        </el-button>
      </div>
      <p class="muted">输入插入位置的步号，0 为开头，留空为末尾。</p>
    </details>

    <el-empty
      v-if="!steps.length"
      :description="readonly ? '暂无步骤' : '添加步骤以编排用例'"
    />

    <div v-else class="step-layout">
      <nav class="step-navigation" aria-label="步骤导航">
        <div
          v-for="(block, blockIndex) in blocks"
          :key="block.key"
          class="phase"
        >
          <div
            class="phase-head"
            :class="{ active: activeBlock?.key === block.key }"
          >
            <button
              type="button"
              class="phase-toggle"
              :aria-expanded="!collapsed[block.key]"
              :aria-controls="`${phaseListId}-${blockIndex}`"
              @click="collapsed[block.key] = !collapsed[block.key]"
            >
              <span class="phase-arrow" aria-hidden="true">{{
                collapsed[block.key] ? "▸" : "▾"
              }}</span>
              <strong>{{ block.name || "未分板块" }}</strong>
              <span class="muted">{{ block.items.length }} 步</span>
              <span v-if="blockProblems(block)" class="step-problem"
                >{{ blockProblems(block) }} 步待修</span
              >
            </button>
            <el-button
              v-if="block.name && !readonly"
              text
              size="small"
              @click="renameBlock(block)"
            >
              重命名
            </el-button>
          </div>
          <ol
            v-show="!collapsed[block.key]"
            :id="`${phaseListId}-${blockIndex}`"
            class="step-list"
          >
            <li v-for="{ step, index } in block.items" :key="index">
              <button
                type="button"
                class="step-row"
                :class="{ active: editing === index }"
                :aria-current="editing === index ? 'step' : undefined"
                :draggable="!readonly"
                @click="selectStep(index)"
                @dragstart="dragStart(index)"
                @dragend="dragFrom = null"
                @dragover.prevent
                @drop="drop(index)"
              >
                <span
                  v-if="!readonly"
                  class="drag-handle"
                  title="拖拽排序"
                  aria-hidden="true"
                  >⠿</span
                >
                <span class="step-number">{{ index + 1 }}</span>
                <span class="step-description">
                  <strong :title="stepSummary(step)">{{
                    stepSummary(step)
                  }}</strong>
                  <span class="step-metadata">
                    <span class="keyword-code">{{ step.keyword_code }}</span>
                    <span v-if="draft" :title="step.generated?.note">{{ origins[step.generated?.origin] || "手动添加" }}</span>
                    <span
                      v-if="step.session && step.session !== 'default'"
                      :title="`会话 ${step.session}`"
                      >{{ step.session }}</span
                    >
                    <span v-if="!step.enabled">已停用</span>
                    <span
                      v-if="stepProblems[index]"
                      class="step-problem"
                      :title="stepProblems[index] || undefined"
                      >待修正</span
                    >
                  </span>
                </span>
              </button>
            </li>
          </ol>
        </div>
      </nav>

      <section v-if="activeStep" class="step-detail" aria-label="步骤详情">
        <div class="detail-header">
          <div class="detail-heading">
            <div class="detail-meta">
              <span
                >第 {{ editing + 1 }} 步 ·
                {{ activeBlock?.name || "未分板块" }}</span
              >
              <el-tag
                size="small"
                :type="activeStep.enabled ? 'primary' : 'info'"
                >{{ activeCode }}</el-tag
              >
              <el-tag v-if="!activeStep.enabled" size="small" type="info"
                >已停用</el-tag
              >
              <el-tag v-if="readonly" size="small" effect="plain" type="info"
                >只读</el-tag
              >
            </div>
            <h3>
              {{ activeAssertion ? "检查结果" : stepSummary(activeStep) }}
            </h3>
          </div>
          <el-button
            v-if="caseId && !readonly"
            size="small"
            :loading="probeBusy"
            @click="probe(editing)"
          >
            试运行到此
          </el-button>
        </div>
        <dl v-if="activeAssertion" class="assertion-preview">
          <div>
            <dt>检查目标</dt>
            <dd>{{ activeAssertion.target }}</dd>
          </div>
          <div>
            <dt>期望结果</dt>
            <dd>{{ activeAssertion.result }}</dd>
          </div>
        </dl>
        <div v-if="!readonly" class="step-actions">
          <el-button
            text
            size="small"
            :disabled="editing === 0"
            @click="move(editing, -1)"
            >上移</el-button
          >
          <el-button
            text
            size="small"
            :disabled="editing === steps.length - 1"
            @click="move(editing, 1)"
            >下移</el-button
          >
          <el-button text size="small" @click="duplicate(editing)"
            >复制</el-button
          >
          <el-button text size="small" type="danger" @click="remove(editing)"
            >删除</el-button
          >
        </div>

        <el-alert
          v-if="stepProblems[editing]"
          class="validation-alert"
          type="error"
          :closable="false"
          show-icon
          :title="stepProblems[editing] || undefined"
        />
        <el-form
          v-if="activeStep"
          :key="editing"
          label-position="top"
          size="small"
          :disabled="readonly"
          @submit.prevent
        >
          <el-form-item label="操作">
            <el-select
              :model-value="activeCode"
              filterable
              @change="changeCode"
            >
              <el-option-group
                v-for="group in groupedKeywords"
                :key="group.label"
                :label="`${group.label} — ${group.hint}`"
              >
                <el-option
                  v-for="item in group.items"
                  :key="item.code"
                  :label="keywordLabel(item.code)"
                  :value="item.code"
                />
              </el-option-group>
            </el-select>
            <span
              v-if="keywordByCode[activeCode]?.description"
              class="muted inline-hint"
              >{{ keywordByCode[activeCode].description }}</span
            >
          </el-form-item>

          <el-form-item
            v-if="activeDisc"
            :label="activeAssertion ? '检查方式' : fieldLabel(activeDisc.name)"
          >
            <el-select
              :model-value="activeStep.params[activeDisc.name]"
              @change="changeBranch"
            >
              <el-option
                v-for="option in activeDisc.options"
                :key="option.key"
                :label="
                  activeAssertion
                    ? ASSERT_CONDITIONS[option.key] || option.label
                    : option.label
                "
                :value="option.key"
              />
            </el-select>
          </el-form-item>

          <template v-if="needsElement(activeCode, activeStep.params)">
            <el-form-item v-if="canFilterByPage" label="所属页面">
              <el-select
                :model-value="elementPageId ?? 0"
                @change="changeElementPage"
              >
                <el-option label="全部页面" :value="0" />
                <el-option
                  v-for="page in pageChoices"
                  :key="page.id"
                  :label="page.name"
                  :value="page.id"
                />
              </el-select>
              <span class="muted inline-hint"
                >只用来缩小目标元素的查找范围</span
              >
            </el-form-item>
            <el-form-item label="目标元素">
              <div class="element-picker">
                <el-select
                  v-model="activeStep.element_id"
                  filterable
                  clearable
                  placeholder="选择目标元素"
                >
                  <el-option
                    v-for="item in elementChoices"
                    :key="item.id"
                    :label="`${activeCode === 'ASSERT' ? assertionTarget(item) : item.name}  ·  ${item.locator_type}=${item.locator_value}`"
                    :value="item.id"
                  >
                    <span>{{ activeCode === "ASSERT" ? assertionTarget(item) : item.name }}</span>
                    <span class="muted option-meta">
                      <template v-if="activeCode === 'ASSERT' && assertionTarget(item) !== item.name">
                        {{ item.name }} ·
                      </template>
                      {{ item.locator_type }}={{ item.locator_value }} ·
                      {{ (item.allowed_actions || []).join("/") }}
                    </span>
                  </el-option>
                </el-select>
                <el-button
                  v-if="canOpenLibrary"
                  class="library-button"
                  @click="emit('library')"
                  >打开元素库</el-button
                >
              </div>
              <span v-if="activeSources" class="muted inline-hint">{{
                activeSources
              }}</span>
            </el-form-item>
          </template>

          <el-form-item
            v-for="field in activeFields"
            :key="field.name"
            :label="fieldLabel(field.name)"
            :required="field.required"
          >
            <el-switch
              v-if="field.kind === 'boolean'"
              v-model="activeStep.params[field.name]"
            />
            <el-input-number
              v-else-if="field.kind === 'number'"
              v-model="activeStep.params[field.name]"
              :min="field.min"
              :max="field.max"
              controls-position="right"
            />
            <el-select
              v-else-if="field.kind === 'enum'"
              v-model="activeStep.params[field.name]"
            >
              <el-option
                v-for="option in field.options"
                :key="option"
                :label="option"
                :value="option"
              />
            </el-select>
            <el-select
              v-else-if="field.kind === 'list'"
              v-model="activeStep.params[field.name]"
              multiple
              filterable
              allow-create
              default-first-option
              placeholder="输入后回车，可多个"
            />
            <div v-else-if="field.kind === 'source'" class="source-control">
              <el-select
                :model-value="sourceOf(field, activeStep.params[field.name])"
                :aria-label="`${fieldLabel(field.name)}来源`"
                @change="(value: string) => setSource(activeStep, field, value)"
              >
                <el-option label="文本" value="text" />
                <el-option
                  v-for="source in field.sources"
                  :key="source.key"
                  :label="source.label"
                  :value="source.key"
                />
              </el-select>
              <el-input
                :model-value="sourceValue(activeStep.params[field.name])"
                :aria-label="fieldLabel(field.name)"
                @update:model-value="
                  (value: string) => setSourceValue(activeStep, field, value)
                "
              />
            </div>
            <el-select
              v-else-if="canChoosePage && field.name === 'page'"
              v-model="activeStep.params.page"
              filterable
              placeholder="选择或搜索页面"
            >
              <el-option
                v-for="page in pageOptions"
                :key="page.page_key"
                :label="page.name || page.page_key"
                :value="page.page_key"
                :disabled="page.disabled"
              />
            </el-select>
            <el-select
              v-else-if="canChooseRole && field.name === 'role'"
              v-model="activeStep.params.role"
              filterable
              placeholder="选择或搜索角色"
            >
              <el-option
                v-for="role in roleOptions"
                :key="role"
                :label="role"
                :value="role"
              />
            </el-select>
            <el-input v-else v-model="activeStep.params[field.name]" />
          </el-form-item>

          <details class="advanced-settings">
            <summary>步骤设置</summary>
            <div class="advanced-fields">
              <el-form-item label="所属板块">
                <el-select
                  v-model="activeStep.section"
                  filterable
                  clearable
                  allow-create
                  default-first-option
                  placeholder="选择或输入板块"
                >
                  <el-option
                    v-for="name in sectionNames"
                    :key="name"
                    :label="name"
                    :value="name"
                  />
                </el-select>
                <span class="muted inline-hint">同一板块的步骤须连续。</span>
              </el-form-item>
              <el-form-item label="会话">
                <el-select
                  v-model="activeStep.session"
                  filterable
                  allow-create
                  default-first-option
                >
                  <el-option
                    v-for="name in sessionNames"
                    :key="name"
                    :label="name"
                    :value="name"
                  />
                </el-select>
                <span class="muted inline-hint"
                  >同名步骤共用同一份登录状态。</span
                >
              </el-form-item>
              <el-form-item label="前置状态">
                <el-select
                  v-model="activeStep.precondition_state_id"
                  clearable
                  placeholder="不检查"
                >
                  <el-option
                    v-for="item in states"
                    :key="item.id"
                    :label="item.name"
                    :value="item.id"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="后置状态">
                <el-select
                  v-model="activeStep.expected_state_id"
                  clearable
                  placeholder="不检查"
                >
                  <el-option
                    v-for="item in states"
                    :key="item.id"
                    :label="item.name"
                    :value="item.id"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="超时（毫秒）">
                <el-input-number
                  v-model="activeStep.timeout_ms"
                  :min="0"
                  :max="120000"
                  controls-position="right"
                />
              </el-form-item>
              <el-form-item label="启用步骤">
                <el-switch v-model="activeStep.enabled" />
              </el-form-item>
            </div>
          </details>
        </el-form>
      </section>
    </div>
  </div>

  <el-dialog
    v-model="helpOpen"
    title="关键字帮助"
    width="min(800px, 94vw)"
    destroy-on-close
  >
    <KeywordHelp v-if="helpOpen" />
  </el-dialog>

  <el-dialog
    v-model="probeOpen"
    title="单步试运行"
    width="min(900px, 94vw)"
    destroy-on-close
  >
    <template v-if="probeResult">
      <p class="muted">
        跑了 {{ probeResult.ran_steps }} /
        {{ probeResult.total_steps }} 步，耗时
        {{ probeResult.duration_ms }}ms。{{ probeResult.note }}
      </p>
      <div
        v-for="item in probeResult.steps"
        :key="item.step_no"
        class="probe-row"
      >
        <el-tag
          size="small"
          :type="item.status === 'PASS' ? 'success' : 'danger'"
        >
          {{ item.status }}
        </el-tag>
        <strong>#{{ item.step_no }} {{ item.keyword_code }}</strong>
        <span class="muted">{{ item.duration_ms }}ms</span>
        <span v-if="item.message" class="step-problem">{{ item.message }}</span>
      </div>
      <img
        v-if="probeResult.screenshot"
        class="probe-shot"
        :src="`data:image/png;base64,${probeResult.screenshot}`"
        alt="试运行截图"
      />
    </template>
  </el-dialog>
</template>

<style scoped>
.step-editor {
  container: step-editor / inline-size;
  min-width: 0;
}
.editor-toolbar,
.detail-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
}
.editor-actions,
.step-actions,
.template-controls,
.detail-meta,
.step-metadata {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
}
.editor-actions :deep(.el-button + .el-button),
.step-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.saved-hint {
  color: #2f7d4f;
  font-size: 13px;
  line-height: 1.4;
}
.template-apply {
  margin-top: 10px;
}
.template-apply summary,
.advanced-settings summary {
  width: fit-content;
  padding: 5px 0;
  color: var(--el-text-color-regular);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.template-controls {
  margin: 8px 0 4px;
}
.template-select {
  width: min(240px, 100%);
}
.step-layout {
  display: grid;
  grid-template-columns: minmax(235px, 0.7fr) minmax(0, 1fr);
  align-items: start;
  gap: 16px;
  margin-top: 12px;
}
.step-navigation,
.step-detail {
  min-width: 0;
  border: 1px solid var(--el-border-color);
  border-radius: 10px;
  background: var(--el-bg-color);
}
.step-navigation {
  max-height: min(65vh, 620px);
  overflow: auto;
  padding: 8px;
  background: var(--el-fill-color-lighter);
}
.phase + .phase {
  margin-top: 6px;
}
.phase-head {
  display: flex;
  align-items: center;
  border-radius: 6px;
  background: var(--el-fill-color-light);
}
.phase-head.active {
  background: var(--el-color-primary-light-9);
}
.phase-toggle,
.step-row {
  display: flex;
  align-items: center;
  min-width: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-primary);
  text-align: left;
  cursor: pointer;
}
.phase-toggle {
  flex: 1;
  flex-wrap: wrap;
  column-gap: 7px;
  padding: 8px;
  font-size: 13px;
}
.phase-toggle strong {
  overflow-wrap: anywhere;
}
.phase-arrow {
  color: var(--el-text-color-secondary);
}
.step-list {
  margin: 4px 0 0;
  padding: 0;
  list-style: none;
}
.step-row {
  gap: 7px;
  width: 100%;
  padding: 6px 8px;
}
.step-row:hover {
  background: var(--el-fill-color);
}
.step-row.active {
  background: var(--el-color-primary-light-9);
  box-shadow: inset 2px 0 var(--el-color-primary);
}
.phase-toggle:focus-visible,
.step-row:focus-visible,
summary:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: -2px;
}
.drag-handle {
  color: var(--el-text-color-secondary);
  cursor: grab;
  user-select: none;
}
.step-number {
  flex: 0 0 2ch;
  align-self: flex-start;
  color: var(--el-text-color-secondary);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  line-height: 1.65;
}
.step-description {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.step-description strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 550;
  line-height: 1.65;
}
.step-metadata {
  gap: 2px 7px;
  font-size: 11px;
  color: var(--el-text-color-secondary);
}
.keyword-code {
  font-family: ui-monospace, monospace;
}
.step-problem {
  color: var(--el-color-danger-dark-2);
  font-size: 11px;
}
.step-detail {
  padding: 14px 16px 16px;
}
.detail-heading {
  min-width: 0;
  overflow-wrap: anywhere;
}
.detail-meta {
  margin-bottom: 6px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.detail-header h3 {
  font-size: 16px;
}
.assertion-preview {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 18px;
  margin: 12px 0;
  padding: 10px 12px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
  overflow-wrap: anywhere;
}
.assertion-preview dt {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.assertion-preview dd {
  margin: 4px 0 0;
  font-size: 13px;
  font-weight: 600;
}
.step-actions {
  margin: 8px 0;
}
.validation-alert,
.detail-header + .el-form {
  margin: 10px 0;
}
.step-detail :deep(.el-form-item) {
  margin-bottom: 12px;
}
.step-detail :deep(.el-form-item__content) {
  max-width: 460px;
}
.inline-hint {
  flex-basis: 100%;
  margin-top: 3px;
}
/* 元素下拉和"打开元素库"并排：抽屉是浮层，不替换步骤详情，所以可以边看边挑。 */
.element-picker {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}
.element-picker :deep(.el-select) {
  flex: 1 1 auto;
  min-width: 0;
}
.library-button {
  flex: 0 0 auto;
}
.source-control {
  display: grid;
  grid-template-columns: 100px minmax(0, 1fr);
  gap: 8px;
  width: 100%;
}
.advanced-settings {
  padding-top: 6px;
  border-top: 1px solid var(--el-border-color-light);
}
.advanced-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
  padding-top: 8px;
}
.option-meta {
  float: right;
  font-size: 11px;
  margin-left: 12px;
}
.probe-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 4px 0;
  border-bottom: 1px solid #f2eef8;
  font-size: 13px;
}
.probe-shot {
  width: 100%;
  margin-top: 10px;
  border: 1px solid #e4dfec;
  border-radius: 6px;
}
@container step-editor (max-width: 650px) {
  .step-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .step-navigation {
    max-height: 18rem;
  }
}
@container step-editor (max-width: 400px) {
  .assertion-preview,
  .advanced-fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
