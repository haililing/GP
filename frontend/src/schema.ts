/**
 * 关键字参数 JSON Schema 动态表单解析器（schema.ts）。
 *
 * 职责概述：
 * 1. 将后端 20 个关键字的参数 JSON Schema 自动投影为前端可渲染的 6 种标准控件描述（text / number / boolean / enum / list / source）。
 * 2. 自动识别 oneOf 多分支关键字（如 WAIT / ASSERT / SCROLL / SCOPE）的分支判据字段（discriminator），并在切换关键字或分支时生成默认参数值（defaultsFor）。
 * 3. 提供与后端一致的元素引用判定（needsElement）及步骤列表的自然语言中文摘要生成（summarize）。
 */

export type JsonSchema = Record<string, any>;

export type Field = {
  name: string;
  kind: "text" | "number" | "boolean" | "enum" | "list" | "source";
  required: boolean;
  options?: string[];
  sources?: { key: string; label: string; prop: string }[];
  min?: number;
  max?: number;
  pattern?: string;
};

/** 分支的中文名。认不出的分支退化成原始值，不会消失。 */
const VARIANT_LABEL: Record<string, string> = {
  "WAIT:fixed": "固定等待",
  "WAIT:visible": "等元素可见",
  "WAIT:hidden": "等元素消失",
  "WAIT:url_contains": "等地址包含",
  "WAIT:load_state": "等加载状态",
  "ASSERT:visible": "断言可见",
  "ASSERT:hidden": "断言消失",
  "ASSERT:text_equals": "断言文本相等",
  "ASSERT:row_exists": "检查记录唯一存在",
  "ASSERT:row_missing": "检查记录不存在",
  "ASSERT:row_count": "检查当前页行数",
  "ASSERT:cell_contains": "检查字段包含",
  "ASSERT:cell_equals": "检查字段等于",
  "ASSERT:text_contains": "断言文本包含",
  "ASSERT:value_equals": "断言输入值",
  "ASSERT:url_contains": "断言地址包含",
  "ASSERT:text_matches": "断言文本匹配正则",
  "ASSERT:number_equals": "断言数值相等",
  "ASSERT:number_between": "断言数值区间",
  "SCROLL:element": "滚到元素",
  "SCROLL:top": "回到顶部",
  "SCROLL:bottom": "滚到底部",
  "SCROLL:delta": "按像素滚动",
  "FRAME:main": "回到主文档",
  "FRAME:enter": "进入 iframe",
  "SCOPE:main": "回到整页",
  "SCOPE:dialog": "限定到弹窗",
  "SCOPE:drawer": "限定到抽屉",
  "SCOPE:css": "限定到任意子树",
  "WAIT_NETWORK:idle": "等网络安静",
  "WAIT_NETWORK:response": "等指定响应",
};

const SOURCE_LABEL: Record<string, string> = {
  secret_ref: "凭据",
  term: "术语",
};

/** 字段中文名。只影响显示，不影响 Schema 本身——认不出的字段退回原名，不会消失。 */
const FIELD_LABEL: Record<string, string> = {
  path: "路径",
  page: "页面",
  role: "角色",
  value: "输入值",
  by: "按什么选",
  option: "选项",
  kind: "方式",
  mode: "滚动方式",
  action: "动作",
  duration_ms: "等待时长(ms)",
  state: "加载状态",
  key_field:"定位列",key_value:"定位值",column:"检查字段",check_state:"复选框状态",
  expected: "期望值",
  pattern: "正则",
  tolerance: "容差",
  min: "下限",
  max: "上限",
  var: "变量名",
  source: "取值来源",
  attr: "属性名",
  group: "捕获组",
  delta_y: "纵向像素",
  files: "文件",
  clear: "先清空",
  timeout_ms: "超时(ms)",
  url_contains: "地址包含",
  status: "状态码",
  secret_ref: "凭据",
  term: "术语",
  // ---- B1：接口 / 库 / 数据准备 ----
  sql: "只读 SQL",
  method: "请求方法",
  url: "请求地址",
  body: "请求体 JSON",
  headers: "附加请求头",
  body_path: "响应字段路径",
  equals: "期望值",
  params: "占位符映射",
  expect: "期望值列表",
  expect_rows: "期望行数",
  within_ms: "等待上限(ms)",
  invariants: "跑项目不变量",
  into: "写入变量",
  // ---- B4：作用域 ----
  title_contains: "标题包含",
  index: "第几个",
};

export function fieldLabel(name: string): string {
  return FIELD_LABEL[name] || name;
}

/** 找出 oneOf 的分支判据（那个"每个分支都必填、取值集合确定"的字段）。
 *
 * 一个分支可以是 `const`（单值）也可以是 `enum`（多值，如 WAIT 的 visible/hidden 同属一支）。
 * 两种都要摊平成独立的选项，否则 WAIT 会被判成"没有判据"，表单退化成空。
 */
// 关键字管理 · 识别参数分支
// 同一操作可能有多组参数。先确定区分分支的字段，再由 branchOf 按当前选项找到匹配的结构。
export function discriminator(
  code: string,
  schema: JsonSchema,
): { name: string; options: { key: string; label: string }[] } | null {
  const variants: JsonSchema[] = schema?.oneOf || [];
  if (variants.length < 2) return null;
  const required: string[] = variants[0]?.required || [];
  for (const name of required) {
    const values: string[][] = [];
    for (const variant of variants) {
      const prop = variant?.properties?.[name];
      const keys = prop?.const !== undefined ? [String(prop.const)] : Array.isArray(prop?.enum) ? prop.enum.map(String) : [];
      if (!keys.length) {
        values.length = 0;
        break;
      }
      values.push(keys);
    }
    if (!values.length) continue;
    const flat = values.flat();
    return {
      name,
      options: flat.map((key) => ({
        key,
        label: VARIANT_LABEL[`${code}:${key}`] || key,
      })),
    };
  }
  return null;
}

/** 取某个分支（或整个 schema）的字段列表，跳过判据字段。 */
// 关键字管理 · 构建参数表单字段
// 将参数定义中的属性和必填项转换为编辑器字段。分支选择器已单独显示时，由 skip 跳过该项。
export function fieldsOf(schema: JsonSchema, skip?: string): Field[] {
  const properties = schema?.properties || {};
  const required: string[] = schema?.required || [];
  const fields: Field[] = [];
  for (const [name, raw] of Object.entries<JsonSchema>(properties)) {
    if (name === skip) continue;
    const field = describe(name, raw, required.includes(name));
    if (field) fields.push(field);
  }
  return fields;
}

// 将单个 JSON Schema 属性定义转换为前端表单控件描述（支持布尔开关、数值框、数组列表、枚举下拉、普通文本及凭据/术语多源输入）。
function describe(name: string, raw: JsonSchema, required: boolean): Field | null {
  if (!raw) return null;
  // const 只出现在判据字段上，正常会被 skip 掉；这里兜底成文本框，免得整行消失。
  if (raw.const !== undefined) return { name, kind: "text", required };
  if (raw.type === "boolean") return { name, kind: "boolean", required };
  if (raw.type === "integer" || raw.type === "number")
    return { name, kind: "number", required, min: raw.minimum, max: raw.maximum };
  if (raw.type === "array") return { name, kind: "list", required };
  if (Array.isArray(raw.enum)) return { name, kind: "enum", required, options: raw.enum };
  if (raw.type === "string")
    return { name, kind: "text", required, pattern: raw.pattern, max: raw.maxLength };
  if (Array.isArray(raw.oneOf)) {
    // 纯字符串分支：本质还是文本框
    if (raw.oneOf.every((item: JsonSchema) => item?.type === "string"))
      return { name, kind: "text", required };
    const sources = raw.oneOf
      .filter((item: JsonSchema) => item?.type === "object")
      .map((item: JsonSchema) => {
        const prop = (item?.required || [])[0];
        return prop ? { key: prop, label: SOURCE_LABEL[prop] || prop, prop } : null;
      })
      .filter(Boolean) as { key: string; label: string; prop: string }[];
    if (sources.length) return { name, kind: "source", required, sources };
  }
  return null;
}

/** 认不出的字段形状：由测试断言"必须为空"，避免某个新关键字静默变成空表单。 */
export function unhandledShape(schema: JsonSchema, skip?: string): string[] {
  const properties = schema?.properties || {};
  const missing: string[] = [];
  for (const [name, raw] of Object.entries<JsonSchema>(properties)) {
    if (name === skip) continue;
    if (!describe(name, raw, false)) missing.push(name);
  }
  return missing;
}

/** 按分支取默认参数。 */
// 关键字管理 · 初始化操作参数
// 新增步骤或切换关键字时按目标操作取默认值，避免上一个动作的字段混入请求。
export function defaultsFor(schema: JsonSchema, code = ""): Record<string, any> {
  const disc = discriminator(code, schema);
  const branch = disc ? branchOf(schema, disc, disc.options[0].key) : schema;
  const value: Record<string, any> = {};
  if (disc) value[disc.name] = disc.options[0].key;
  for (const field of fieldsOf(branch || {}, disc?.name)) {
    value[field.name] =
      field.kind === "boolean"
        ? false
        : field.kind === "number"
          ? (field.min ?? 0)
          : field.kind === "enum"
            ? (field.options || [""])[0]
            : field.kind === "list"
              ? []
              : field.kind === "source"
                ? ""
                : "";
  }
  return value;
}

export function branchOf(schema: JsonSchema, disc: { name: string }, key: string): JsonSchema | null {
  const variants: JsonSchema[] = schema?.oneOf || [];
  return (
    variants.find((variant) => {
      const prop = variant?.properties?.[disc.name];
      const values =
        prop?.const !== undefined ? [String(prop.const)] : Array.isArray(prop?.enum) ? prop.enum.map(String) : [];
      return values.includes(String(key));
    }) || null
  );
}

/** 哪些关键字必须引用元素。与后端 validation.py 的判断保持一致。 */
// 界面元素 · 判断是否需要选择元素
// 步骤编辑器据此显示控件选择或清空引用。服务端由 keyword_needs_element 再检查一次。
export function needsElement(code: string, params: Record<string, any> = {}): boolean {
  if (["CLICK", "INPUT", "SELECT", "HOVER", "UPLOAD"].includes(code)) return true;
  if (["WAIT", "ASSERT"].includes(code))
    return !["fixed", "url_contains", "load_state"].includes(params?.kind);
  if (code === "EXTRACT") return params?.source !== "url";
  if (code === "SCROLL") return params?.mode === "element";
  return false;
}

/** 一行"人话"摘要，让人扫一眼就知道这步在干什么。 */
// 把关键字参数转为可读的步骤说明，执行时仍传结构化数据。
export function summarize(
  step: Record<string, any>,
  elements: Record<number, any> = {},
  pages: Record<string, any> = {},
): string {
  const code = step?.keyword_code || "";
  const params = step?.params || {};
  const element = elements[step?.element_id];
  const name = element?.name || (step?.element_id ? `#${step.element_id}` : "元素");
  switch (code) {
    case "OPEN_PAGE":
      return `打开页面「${pages[params.page]?.name || params.page || "?"}」`;
    case "OPEN":
      return `打开「${params.path || "/"}」`;
    case "LOGIN":
      return `以角色「${params.role || "?"}」登录`;
    case "CLICK":
      if(params.check_state) return `${params.check_state==="checked"?"勾选":"取消勾选"}「${name}」`;
      return `点击「${name}」`;
    case "HOVER":
      return `悬停「${name}」`;
    case "INPUT":
      return `在「${name}」输入${valueText(params.value)}`;
    case "SELECT":
      return `在「${name}」选择选项「${params.option || "?"}」`;
    case "UPLOAD":
      return `向「${name}」上传 ${(params.files || []).length} 个文件`;
    case "SCROLL":
      return params.mode === "element"
        ? `滚动到「${name}」`
        : `滚动页面（${{ top: "回顶", bottom: "到底" }[params.mode as string] || `${params.delta_y ?? 0}px`}）`;
    case "FRAME":
      return params.action === "main" ? "回到主文档" : `进入 iframe（${params.by}=${params.value}）`;
    case "SCOPE":
      if (params.mode === "main") return "作用域回到整页";
      if (params.mode === "css") return `限定在「${params.value || "?"}」内`;
      return `限定在${{ dialog: "弹窗", drawer: "抽屉" }[params.mode as string] || params.mode}${
        params.title_contains ? `「${params.title_contains}」` : ""
      }内`;
    case "WAIT_NETWORK":
      return params.kind === "idle"
        ? "等待网络安静"
        : `等待响应 ${params.url_contains}${params.status ? ` → ${params.status}` : ""}`;
    case "WAIT":
      return `等待 ${waitText(params, name)}`;
    case "ASSERT":
      return `断言「${name}」${assertText(params)}`;
    case "EXTRACT":
      return `从「${name}」提取变量 ${params.var || "?"}`;
    case "REQUEST":
      return `发 ${params.method || "GET"} 请求 ${params.url || "?"} → ${params.var || "?"}`;
    case "ASSERT_RESPONSE":
      return params.body_path
        ? `断言响应 ${params.url_contains || "?"} 的 ${params.body_path} = ${params.equals ?? ""}`
        : `断言响应 ${params.url_contains || "?"} 状态 ${params.status ?? "?"}`;
    case "ASSERT_DB":
      return params.invariants ? "检查项目不变量" : `断言库：${params.sql || "?"}`;
    case "PICK_DATA":
      return `按条件取数据 → ${(params.into || []).length} 个变量`;
    default:
      return code || "未选择关键字";
  }
}

function valueText(value: any): string {
  if (typeof value === "string") return value ? `「${value}」` : "内容";
  if (value?.secret_ref) return `凭据「${value.secret_ref}」`;
  if (value?.term) return `术语「${value.term}」`;
  return "内容";
}

function waitText(params: Record<string, any>, name: string): string {
  switch (params.kind) {
    case "fixed":
      return `${params.duration_ms ?? 0}ms`;
    case "visible":
      return `「${name}」可见`;
    case "hidden":
      return `「${name}」消失`;
    case "url_contains":
      return `地址包含「${params.expected}」`;
    case "load_state":
      return `加载状态 ${params.state}`;
    default:
      return "条件";
  }
}

function assertText(params: Record<string, any>): string {
  switch (params.kind) {
    case "visible":
      return "可见";
    case "hidden":
      return "不可见";
    case "text_equals":
      return `文本等于「${params.expected}」`;
    case "text_contains":
      return `文本包含「${params.expected}」`;
    case "value_equals":
      return `输入值等于「${params.expected}」`;
    case "url_contains":
      return `地址包含「${params.expected}」`;
    case "text_matches":
      return `文本匹配 /${params.pattern}/`;
    case "number_equals":
      return `数值等于 ${params.expected}`;
    case "number_between":
      return `数值在 ${params.min}–${params.max} 之间`;
    default:
      return "条件";
  }
}
