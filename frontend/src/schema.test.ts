import { describe, expect, test } from "vitest";
import {
  branchOf,
  defaultsFor,
  discriminator,
  fieldsOf,
  needsElement,
  summarize,
  unhandledShape,
} from "./schema";

/** 平台 14 个关键字的真实 Schema 形状（与后端 KEYWORD_SCHEMAS 对齐）。 */
const obj = (properties: any, required: string[] = []) => ({
  type: "object",
  properties,
  required,
  additionalProperties: false,
});
const KEY = { type: "string", pattern: "^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$" };
const NONEMPTY = { type: "string", minLength: 1, maxLength: 4096 };
const SECRET = obj({ secret_ref: { type: "string" } }, ["secret_ref"]);
const TERM_REF = obj({ term: KEY }, ["term"]);
const TEXT_VALUE = { oneOf: [{ type: "string" }, TERM_REF] };

const CATALOG: Record<string, any> = {
  OPEN: obj({ path: { type: "string", maxLength: 2048 } }),
  OPEN_PAGE: obj({ page: KEY }, ["page"]),
  LOGIN: obj({ role: { type: "string" } }, ["role"]),
  CLICK: obj({}),
  INPUT: obj({ value: { oneOf: [{ type: "string" }, SECRET, TERM_REF] } }, ["value"]),
  SELECT: obj({ by: { enum: ["label", "value"] }, option: NONEMPTY }, ["by", "option"]),
  WAIT: {
    oneOf: [
      obj({ kind: { const: "fixed" }, duration_ms: { type: "integer", minimum: 0, maximum: 10000 } }, [
        "kind",
        "duration_ms",
      ]),
      obj({ kind: { enum: ["visible", "hidden"] } }, ["kind"]),
      obj({ kind: { const: "url_contains" }, expected: NONEMPTY }, ["kind", "expected"]),
      obj({ kind: { const: "load_state" }, state: { enum: ["domcontentloaded", "load"] } }, [
        "kind",
        "state",
      ]),
    ],
  },
  ASSERT: {
    oneOf: [
      obj({ kind: { enum: ["visible", "hidden"] } }, ["kind"]),
      obj({ kind: { enum: ["text_equals", "text_contains", "value_equals", "url_contains"] }, expected: TEXT_VALUE }, [
        "kind",
        "expected",
      ]),
      obj({ kind: { const: "text_matches" }, pattern: NONEMPTY }, ["kind", "pattern"]),
      obj({ kind: { const: "number_equals" }, expected: { type: "number" } }, ["kind", "expected"]),
    ],
  },
  EXTRACT: {
    oneOf: [
      obj({ var: { type: "string" }, source: { const: "url" } }, ["var", "source"]),
      obj({ var: { type: "string" }, source: { enum: ["text", "value", "attr"] }, attr: NONEMPTY }, [
        "var",
        "source",
      ]),
    ],
  },
  HOVER: obj({}),
  SCROLL: {
    oneOf: [
      obj({ mode: { const: "element" } }, ["mode"]),
      obj({ mode: { const: "top" } }, ["mode"]),
      obj({ mode: { const: "bottom" } }, ["mode"]),
      obj({ mode: { const: "delta" }, delta_y: { type: "integer", minimum: -20000, maximum: 20000 } }, [
        "mode",
        "delta_y",
      ]),
    ],
  },
  UPLOAD: obj(
    { files: { type: "array", items: { type: "string" } }, clear: { type: "boolean" } },
    ["files"],
  ),
  FRAME: {
    oneOf: [
      obj({ action: { const: "main" } }, ["action"]),
      obj({ action: { const: "enter" }, by: { enum: ["url", "name"] }, value: NONEMPTY }, [
        "action",
        "by",
        "value",
      ]),
    ],
  },
  WAIT_NETWORK: {
    oneOf: [
      obj({ kind: { const: "idle" }, timeout_ms: { type: "integer", minimum: 0, maximum: 60000 } }, [
        "kind",
      ]),
      obj({ kind: { const: "response" }, url_contains: NONEMPTY, status: { type: "integer" } }, [
        "kind",
        "url_contains",
      ]),
    ],
  },
};

describe("Schema 投影", () => {
  test("每个关键字的每个分支都能被渲染成已知字段形状", () => {
    for (const [code, schema] of Object.entries(CATALOG)) {
      const disc = discriminator(code, schema);
      const variants = schema.oneOf || [schema];
      for (const variant of variants) {
        expect(
          unhandledShape(variant, disc?.name),
          `${code} 出现了前端不认识的字段形状`,
        ).toEqual([]);
      }
    }
  });

  test("oneOf 的判据能被识别出来，且分支名是中文", () => {
    const disc = discriminator("WAIT", CATALOG.WAIT)!;
    expect(disc.name).toBe("kind");
    expect(disc.options[0].label).toBe("固定等待");
    expect(disc.options.map((o) => o.key)).toContain("url_contains");
  });

  test("多值枚举不会被误判成判据", () => {
    // SELECT 的 by 是 enum 但每个分支取值不同，不能当判据
    expect(discriminator("SELECT", CATALOG.SELECT)).toBeNull();
  });

  test("分支默认值只包含该分支的字段", () => {
    const defaults = defaultsFor(CATALOG.WAIT, "WAIT");
    expect(defaults.kind).toBe("fixed");
    expect(defaults).toHaveProperty("duration_ms");
    expect(defaults).not.toHaveProperty("state");
  });

  test("凭据/术语/文本 三选一被识别成 source 字段", () => {
    const fields = fieldsOf(CATALOG.INPUT);
    expect(fields[0].kind).toBe("source");
    expect(fields[0].sources?.map((s) => s.label)).toEqual(["凭据", "术语"]);
  });

  test("分支切换后字段跟着变", () => {
    const disc = discriminator("ASSERT", CATALOG.ASSERT)!;
    const branch = branchOf(CATALOG.ASSERT, disc, "text_equals")!;
    const names = fieldsOf(branch, disc.name).map((f) => f.name);
    expect(names).toContain("expected");
    const numberBranch = branchOf(CATALOG.ASSERT, disc, "number_equals")!;
    expect(fieldsOf(numberBranch, disc.name)[0].kind).toBe("number");
  });
});

describe("元素引用规则（与后端 validation.py 对齐）", () => {
  test("引用元素的关键字", () => {
    for (const code of ["CLICK", "INPUT", "SELECT", "HOVER", "UPLOAD"]) {
      expect(needsElement(code, {}), code).toBe(true);
    }
  });

  test("按参数分支判断的关键字", () => {
    expect(needsElement("WAIT", { kind: "fixed" })).toBe(false);
    expect(needsElement("WAIT", { kind: "visible" })).toBe(true);
    expect(needsElement("ASSERT", { kind: "url_contains" })).toBe(false);
    expect(needsElement("ASSERT", { kind: "visible" })).toBe(true);
    expect(needsElement("SCROLL", { mode: "bottom" })).toBe(false);
    expect(needsElement("SCROLL", { mode: "element" })).toBe(true);
    expect(needsElement("EXTRACT", { source: "url" })).toBe(false);
    expect(needsElement("EXTRACT", { source: "text" })).toBe(true);
    expect(needsElement("FRAME", {})).toBe(false);
  });
});

describe("人话摘要", () => {
  const elements = { 5: { id: 5, name: "登录按钮" } };
  const pages = { "dashboard.member": { name: "工作台" } };

  test("常见关键字", () => {
    expect(summarize({ keyword_code: "CLICK", element_id: 5 }, elements, pages)).toBe(
      "点击「登录按钮」",
    );
    expect(
      summarize({ keyword_code: "OPEN_PAGE", params: { page: "dashboard.member" } }, elements, pages),
    ).toBe("打开页面「工作台」");
    expect(
      summarize({ keyword_code: "SCROLL", params: { mode: "bottom" } }, elements, pages),
    ).toBe("滚动页面（到底）");
    expect(
      summarize({ keyword_code: "ASSERT", element_id: 5, params: { kind: "text_equals", expected: "成功" } }, elements, pages),
    ).toBe("断言「登录按钮」文本等于「成功」");
  });

  test("输入值的三种来源都说得清", () => {
    expect(
      summarize({ keyword_code: "INPUT", element_id: 5, params: { value: "abc" } }, elements, pages),
    ).toContain("「abc」");
    expect(
      summarize({ keyword_code: "INPUT", element_id: 5, params: { value: { secret_ref: "pwd" } } }, elements, pages),
    ).toContain("凭据「pwd」");
  });

  test("作用域要说出限定到哪儿，否则列表里看不出后面几步落在哪个弹窗", () => {
    expect(summarize({ keyword_code: "SCOPE", params: { mode: "main" } }, elements, pages)).toBe(
      "作用域回到整页",
    );
    expect(
      summarize(
        { keyword_code: "SCOPE", params: { mode: "dialog", title_contains: "新增设备" } },
        elements,
        pages,
      ),
    ).toBe("限定在弹窗「新增设备」内");
    expect(
      summarize({ keyword_code: "SCOPE", params: { mode: "drawer" } }, elements, pages),
    ).toBe("限定在抽屉内");
    expect(
      summarize(
        { keyword_code: "SCOPE", params: { mode: "css", value: ".el-table__row:has-text('A')" } },
        elements,
        pages,
      ),
    ).toBe("限定在「.el-table__row:has-text('A')」内");
  });
});
