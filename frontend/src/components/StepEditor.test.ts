import { expect, test, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import ElementPlus, { ElMessage } from "element-plus";
import StepEditor from "./StepEditor.vue";

const api = vi.hoisted(() => vi.fn());
vi.mock("../api", () => ({
  api,
  all: async () => [],
  errorMessage: () => "validation error",
}));
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

test("generated draft uses local steps and strips preview metadata without saving", async () => {
  api.mockReset().mockResolvedValue({ items: [] });
  const draft = {
    steps: [{step_no:1, keyword_code:"CLICK", params:{}, element_id:7, enabled:true}],
    step_meta: [{origin:"SCENARIO", note:"查询按钮"}],
  };
  const wrapper = mount(StepEditor, {
    props: { draft, projectId:1, elements:[{id:7,name:"搜索", allowed_actions:["CLICK"]}], states:[], secrets:[] },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  expect(wrapper.text()).toContain("场景规则");
  expect(wrapper.text()).not.toContain("校验并保存步骤");
  expect(wrapper.text()).not.toContain("试运行到此");
  expect(wrapper.vm.draftRows()?.[0]).not.toHaveProperty("generated");
  expect(api.mock.calls.map(c=>c[1])).toEqual(["/keywords?page_size=100"]);
  wrapper.unmount();
});

test("whole-page assertions keep the registered element ID and leave nested targets alone", async () => {
  api.mockReset().mockResolvedValue({ items: [] });
  const elements = [
    { id: 7, name: "工作台内容", locator_type: "css", locator_value: "body", allowed_actions: ["ASSERT"] },
    { id: 8, name: "工单列表", locator_type: "css", locator_value: "body table", allowed_actions: ["ASSERT"] },
  ];
  const steps = elements.map((e, i) => ({
    step_no: i + 1, keyword_code: "ASSERT", element_id: e.id, enabled: true,
    params: { kind: "text_contains", expected: "已完成" },
  }));
  const wrapper = mount(StepEditor, {
    props: { draft: { steps, step_meta: [] }, projectId: 1, elements, states: [], secrets: [] },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  const rows = wrapper.findAll(".step-row");
  expect(rows[0].text()).toContain("当前页全部内容");
  expect(rows[1].text()).toContain("工单列表");
  expect(wrapper.vm.draftRows()).toMatchObject(steps);
  expect(elements[0].name).toBe("工作台内容");
  wrapper.unmount();
});

test("loaded steps can be reordered and removed before one validated atomic save", async () => {
  const rows = [
    {
      step_no: 1,
      keyword_code: "OPEN",
      params: { path: "/" },
      element_id: null,
      precondition_state_id: null,
      expected_state_id: null,
      timeout_ms: null,
      enabled: true,
    },
    {
      step_no: 2,
      keyword_code: "WAIT",
      params: { kind: "fixed", duration_ms: 100 },
      element_id: null,
      precondition_state_id: null,
      expected_state_id: null,
      timeout_ms: null,
      enabled: true,
    },
  ];
  api.mockImplementation(async (method: string, path: string, data: any) =>
    method === "get" ? { steps: rows } : data,
  );
  const wrapper = mount(StepEditor, {
    props: { caseId: 1, projectId: 1, elements: [], states: [], secrets: [] },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  expect(wrapper.findAll(".step-row")).toHaveLength(2);
  await wrapper.findAll(".step-row")[1].trigger("click");
  await wrapper
    .get(".step-detail")
    .findAll("button")
    .find((b) => b.text() === "上移")!
    .trigger("click");
  expect(wrapper.findAll(".step-row")[0].text()).toContain("WAIT");
  await wrapper.findAll(".step-row")[1].trigger("click");
  await wrapper
    .get(".step-detail")
    .findAll("button")
    .find((b) => b.text() === "删除")!
    .trigger("click");
  await wrapper
    .findAll("button")
    .find((b) => b.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const generated = api.mock.calls.find(
    ([method, path]) => method === "post" && path.startsWith("/steps/validate"),
  );
  expect(generated?.[2].steps).toHaveLength(1);
  expect(generated?.[2].steps[0].step_no).toBe(1);
  expect(generated?.[2].steps[0].keyword_code).toBe("WAIT");
  expect(
    api.mock.calls.some(
      ([method, path]) => method === "put" && path === "/test-cases/1/steps",
    ),
  ).toBe(true);
  wrapper.unmount();
});

test("a collapsed phase hides its rows while the selected step remains available to view", async () => {
  const rows = [
    {
      step_no: 1,
      keyword_code: "OPEN",
      section: "提交申请",
      enabled: true,
      params: { path: "/apply" },
    },
    {
      step_no: 2,
      keyword_code: "OPEN",
      section: "审核申请",
      enabled: false,
      params: { path: "/review" },
    },
  ];
  api.mockImplementation(async (_method: string, path: string) =>
    path === "/test-cases/1/steps" ? { steps: rows } : { items: [] },
  );
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements: [],
      states: [],
      secrets: [],
      readonly: true,
    },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  const detail = wrapper.get('[aria-label="步骤详情"]');
  const nav = wrapper.get('nav[aria-label="步骤导航"]');
  expect(detail.text()).toContain("/apply");
  const selected = nav.findAll(".step-row")[1];
  await selected.trigger("click");
  expect(selected.attributes("aria-current")).toBe("step");
  expect(selected.text()).toContain("已停用");
  expect(detail.text()).toContain("/review");
  expect(detail.text()).not.toContain("/apply");
  expect(detail.find("input").attributes()).toHaveProperty("disabled");
  expect(detail.text()).not.toContain("试运行到此");
  await nav.findAll("button[aria-expanded]")[1].trigger("click");
  expect(
    nav.findAll(".step-row").filter((row) => row.isVisible()),
  ).toHaveLength(1);
  expect(detail.text()).toContain("/review");
  wrapper.unmount();
});

test("an assertion on the URL shows a page target and its expected text", async () => {
  const schema = {
    oneOf: [
      {
        properties: { kind: { enum: ["visible", "hidden"] } },
        required: ["kind"],
      },
      {
        properties: {
          kind: {
            enum: [
              "text_equals",
              "text_contains",
              "value_equals",
              "url_contains",
            ],
          },
          expected: { type: "string" },
        },
        required: ["kind", "expected"],
      },
    ],
  };
  const step = {
    step_no: 1,
    keyword_code: "ASSERT",
    enabled: true,
    element_id: null,
    params: { kind: "url_contains", expected: "/accepted" },
  };
  api.mockImplementation(async (_method: string, path: string) =>
    path === "/test-cases/1/steps"
      ? { steps: [step] }
      : { items: [{ code: "ASSERT", enabled: true, schema }] },
  );
  const wrapper = mount(StepEditor, {
    props: { caseId: 1, projectId: 1, elements: [], states: [], secrets: [] },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  const detail = wrapper.get('[aria-label="步骤详情"]');
  expect(detail.text()).toContain("当前页面地址");
  expect(detail.text()).toContain("包含「/accepted」");
  expect(detail.text()).toContain("期望结果");
  expect(
    detail
      .findAll("input")
      .some((input) => input.element.value === "/accepted"),
  ).toBe(true);
  wrapper.unmount();
});

test.each([false, true])(
  "probing the selected second step honors save failure = %s",
  async (saveFails) => {
    api.mockClear();
    const rows = [
      {
        step_no: 1,
        keyword_code: "OPEN",
        enabled: true,
        params: { path: "/start" },
      },
      {
        step_no: 2,
        keyword_code: "OPEN",
        enabled: true,
        params: { path: "/end" },
      },
    ];
    const result = { ran_steps: 2, total_steps: 2, duration_ms: 12, steps: [] };
    api.mockImplementation(async (method: string, path: string, data: any) => {
      if (method === "get")
        return path === "/test-cases/1/steps" ? { steps: rows } : { items: [] };
      if (method === "put" && saveFails) throw new Error("save was rejected");
      if (path === "/test-cases/1/probe") return result;
      return data;
    });
    const wrapper = mount(StepEditor, {
      props: { caseId: 1, projectId: 1, elements: [], states: [], secrets: [] },
      global: { plugins: [ElementPlus] },
    });
    await flushPromises();
    await wrapper.findAll(".step-row")[1].trigger("click");
    await wrapper
      .findAll("button")
      .find((button) => button.text() === "试运行到此")!
      .trigger("click");
    await flushPromises();
    const probeRequests = api.mock.calls.filter(
      ([, path]) => path === "/test-cases/1/probe",
    );
    expect(probeRequests).toEqual(
      saveFails ? [] : [["post", "/test-cases/1/probe", { step_no: 2 }]],
    );
    expect(wrapper.emitted("probe")).toEqual(
      saveFails ? undefined : [[result]],
    );
    wrapper.unmount();
  },
);

test("step session survives load and save, and an illegal name blocks the save", async () => {
  api.mockClear();
  const base = {
    element_id: null,
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
    enabled: true,
  };
  const rows = [
    {
      ...base,
      step_no: 1,
      keyword_code: "LOGIN",
      session: "student",
      params: { role: "student" },
    },
    {
      ...base,
      step_no: 2,
      keyword_code: "OPEN",
      session: "default",
      params: { path: "/" },
    },
  ];
  api.mockImplementation(async (method: string, path: string, data: any) =>
    method === "get" ? { steps: rows } : data,
  );
  const wrapper = mount(StepEditor, {
    props: { caseId: 1, projectId: 1, elements: [], states: [], secrets: [] },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  // 非 default 会话要能一眼看出来，否则"这条用例里有两个人在操作"得靠猜
  expect(wrapper.findAll(".step-row")[0].text()).toContain("student");
  expect(wrapper.findAll(".step-row")[1].text()).not.toContain("student");
  await wrapper
    .findAll("button")
    .find((b) => b.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(([method]) => method === "put");
  expect(saved?.[2].steps.map((s: any) => s.session)).toEqual([
    "student",
    "default",
  ]);
  wrapper.unmount();
});

test("an illegal session name is rejected before the request leaves the browser", async () => {
  api.mockClear();
  const rows = [
    {
      step_no: 1,
      keyword_code: "OPEN",
      session: "Student",
      params: { path: "/" },
      element_id: null,
      precondition_state_id: null,
      expected_state_id: null,
      timeout_ms: null,
      enabled: true,
    },
  ];
  api.mockImplementation(async (method: string, path: string, data: any) =>
    method === "get" ? { steps: rows } : data,
  );
  const wrapper = mount(StepEditor, {
    props: { caseId: 1, projectId: 1, elements: [], states: [], secrets: [] },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  expect(wrapper.text()).toContain("会话名须以小写字母开头");
  await wrapper
    .findAll("button")
    .find((b) => b.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  expect(api.mock.calls.some(([method]) => method === "put")).toBe(false);
  wrapper.unmount();
});

test("editing template steps updates the template and preserves current metadata", async () => {
  api.mockClear();
  const template = {
    id: 7,
    project_id: 2,
    name: "current title",
    description: "preparation",
    enabled: true,
    steps: [
      {
        step_no: 1,
        keyword_code: "OPEN",
        params: { path: "/login" },
        element_id: null,
        precondition_state_id: null,
        expected_state_id: null,
        timeout_ms: null,
        enabled: true,
      },
    ],
  };
  api.mockImplementation(async (method: string, path: string, data: any) =>
    method === "get" ? template : data,
  );
  const wrapper = mount(StepEditor, {
    props: {
      template: { id: 7, name: "stale title" },
      projectId: 2,
      elements: [],
      states: [],
      secrets: [],
    },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  await wrapper
    .findAll("button")
    .find((b) => b.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "patch" && path === "/step-templates/7",
  );
  expect(saved?.[2].name).toBe("current title");
  expect(saved?.[2].steps[0].params.path).toBe("/login");
  expect(api.mock.calls.some(([method]) => method === "put")).toBe(false);
  wrapper.unmount();
});

test("动作下拉显示中文名，选完仍是关键字编码", async () => {
  const rows = [
    {
      step_no: 1,
      keyword_code: "OPEN_PAGE",
      enabled: true,
      params: { path: "/start" },
    },
  ];
  const keywords = [
    { code: "OPEN_PAGE", enabled: true, schema: {} },
    { code: "CLICK", enabled: true, schema: {} },
    { code: "ASSERT", enabled: true, schema: {} },
    { code: "HOVER", enabled: true, schema: {} },
  ];
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: rows };
    if (path.startsWith("/keywords")) return { items: keywords };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: { caseId: 1, projectId: 1, elements: [], states: [], secrets: [] },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  // 下拉的选项文字是中文，但值仍是编码：先按原动作保存一次，确认发出去的是 OPEN_PAGE
  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "put" && path === "/test-cases/1/steps",
  );
  expect(saved?.[2].steps[0].keyword_code).toBe("OPEN_PAGE");

  function detail() {
    return wrapper.get('[aria-label="步骤详情"]');
  }
  function actionItem() {
    return detail()
      .findAll(".el-form-item")
      .find((node: any) => node.get(".el-form-item__label").text() === "操作")!;
  }
  async function optionLabels() {
    await actionItem().get(".el-select__wrapper").trigger("click");
    await flushPromises();
    return Array.from(
      document.querySelectorAll<HTMLElement>(".el-select-dropdown__item"),
    )
      .filter((node) => node.isConnected)
      .map((node) => node.textContent?.trim() || "");
  }
  async function pickAction(name: string) {
    await actionItem().get(".el-select__wrapper").trigger("click");
    await flushPromises();
    const option = Array.from(
      document.querySelectorAll<HTMLElement>(".el-select-dropdown__item"),
    ).find((node) => node.isConnected && node.textContent?.trim() === name);
    expect(option, `下拉里没有「${name}」`).toBeTruthy();
    option!.click();
    await flushPromises();
  }

  const labels = await optionLabels();
  expect(labels).toContain("打开页面");
  expect(labels).toContain("检查结果");
  // 没有中文映射的动作照旧显示编码，也还在选项里
  expect(labels).toContain("HOVER");
  expect(labels).not.toContain("CLICK");
  // 收起下拉，避免后面的点击命中的是菜单
  document.body.click();
  await flushPromises();

  await pickAction("点击");
  expect(actionItem().text()).toContain("点击");
  expect(detail().text()).toContain("CLICK");

  await pickAction("检查结果");
  expect(actionItem().text()).toContain("检查结果");
  expect(detail().text()).toContain("ASSERT");

  await pickAction("HOVER");
  expect(actionItem().text()).toContain("HOVER");
  expect(detail().text()).toContain("HOVER");
  wrapper.unmount();
});

test("选目标元素时按所属页面缩小范围，切筛选不动已选元素、保存仍只存 element_id", async () => {
  const pages = [
    { id: 1, name: "申请页", page_key: "apply", enabled: true },
    { id: 2, name: "审核页", page_key: "review", enabled: true },
  ];
  const elements = [
    {
      id: 5,
      page_id: 1,
      name: "提交",
      locator_type: "css",
      locator_value: "#apply-submit",
      allowed_actions: ["CLICK"],
      enabled: true,
    },
    {
      id: 9,
      page_id: 2,
      name: "提交",
      locator_type: "css",
      locator_value: "#review-submit",
      allowed_actions: ["CLICK"],
      enabled: true,
    },
  ];
  const rows = [
    { step_no: 1, keyword_code: "CLICK", enabled: true, element_id: 5, params: {} },
  ];
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: rows };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "CLICK", enabled: true, schema: {} }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements,
      states: [],
      secrets: [],
      pages,
    },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  function item(label: string) {
    return wrapper
      .get('[aria-label="步骤详情"]')
      .findAll(".el-form-item")
      .find((node: any) => node.get(".el-form-item__label").text() === label)!;
  }
  function openOptions() {
    const shown = Array.from(
      document.querySelectorAll<HTMLElement>(".el-select__popper"),
    ).filter((node) => node.style.display !== "none");
    const root = shown[shown.length - 1];
    return root
      ? Array.from(root.querySelectorAll<HTMLElement>(".el-select-dropdown__item"))
      : [];
  }
  async function openSelect(label: string) {
    await item(label).get(".el-select__wrapper").trigger("click");
    await flushPromises();
    return openOptions();
  }
  function optionTexts(nodes: HTMLElement[]) {
    return nodes.map((node) => node.textContent?.trim() || "");
  }

  // 已有步骤选了第 2 页之外的文案没关系：这里元素 5 属于申请页，页面筛选先跟着元素走
  expect(item("所属页面").text()).toContain("申请页");

  const applyOptions = optionTexts(await openSelect("目标元素"));
  expect(applyOptions.some((text) => text.includes("#apply-submit"))).toBe(true);
  expect(applyOptions.some((text) => text.includes("#review-submit"))).toBe(false);
  document.body.click();
  await flushPromises();

  // 切到审核页：候选换成审核页的按钮，但原来的目标还挂在选中项上
  const pageOptions = await openSelect("所属页面");
  const reviewPage = pageOptions.find((node) => node.textContent?.trim() === "审核页")!;
  expect(reviewPage).toBeTruthy();
  reviewPage.click();
  await flushPromises();
  expect(item("目标元素").text()).toContain("#apply-submit");

  const reviewOptions = optionTexts(await openSelect("目标元素"));
  expect(reviewOptions.some((text) => text.includes("#review-submit"))).toBe(true);
  // 已选元素仍然留在候选里，不会被筛掉
  expect(reviewOptions.some((text) => text.includes("#apply-submit"))).toBe(true);

  const target = openOptions().find((node) =>
    (node.textContent || "").includes("#review-submit"),
  )!;
  target.click();
  await flushPromises();
  expect(item("目标元素").text()).toContain("#review-submit");

  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "put" && path === "/test-cases/1/steps",
  );
  expect(saved?.[2].steps[0].element_id).toBe(9);
  expect(saved?.[2].steps[0]).not.toHaveProperty("page_id");
  expect(saved?.[2].steps[0].keyword_code).toBe("CLICK");

  // 新加的步骤没有目标元素，页面筛选从「全部页面」起步
  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "添加步骤")!
    .trigger("click");
  await flushPromises();
  expect(item("所属页面").text()).toContain("全部页面");
  wrapper.unmount();
});

test("没有页面数据时不显示所属页面，元素仍可照常挑选", async () => {
  const elements = [
    {
      id: 5,
      page_id: 1,
      name: "提交",
      locator_type: "css",
      locator_value: "#apply-submit",
      allowed_actions: ["CLICK"],
      enabled: true,
    },
    {
      id: 9,
      page_id: 2,
      name: "提交",
      locator_type: "css",
      locator_value: "#review-submit",
      allowed_actions: ["CLICK"],
      enabled: true,
    },
  ];
  const rows = [
    { step_no: 1, keyword_code: "CLICK", enabled: true, element_id: null, params: {} },
  ];
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: rows };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "CLICK", enabled: true, schema: {} }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: { caseId: 1, projectId: 1, elements, states: [], secrets: [] },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  const labels = wrapper
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item__label")
    .map((node: any) => node.text());
  expect(labels).not.toContain("所属页面");

  await wrapper
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "目标元素")!
    .get(".el-select__wrapper")
    .trigger("click");
  await flushPromises();
  const shown = Array.from(
    document.querySelectorAll<HTMLElement>(".el-select__popper"),
  ).filter((node) => node.style.display !== "none");
  const texts = Array.from(
    shown[shown.length - 1].querySelectorAll<HTMLElement>(".el-select-dropdown__item"),
  ).map((node) => node.textContent?.trim() || "");
  expect(texts.some((text) => text.includes("#apply-submit"))).toBe(true);
  expect(texts.some((text) => text.includes("#review-submit"))).toBe(true);
  wrapper.unmount();
});

test("可编辑步骤时能从目标元素旁边打开元素库，点击不动当前步骤与已选元素", async () => {
  const elements = [
    {
      id: 5,
      page_id: 1,
      name: "提交",
      locator_type: "css",
      locator_value: "#apply-submit",
      allowed_actions: ["CLICK"],
      enabled: true,
    },
  ];
  const rows = [
    { step_no: 1, keyword_code: "CLICK", enabled: true, element_id: 5, params: {} },
  ];
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: rows };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "CLICK", enabled: true, schema: {} }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements,
      states: [],
      secrets: [],
      pages: [{ id: 1, name: "申请页", page_key: "apply", enabled: true }],
      canOpenLibrary: true,
    },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  function item(label: string) {
    return wrapper
      .get('[aria-label="步骤详情"]')
      .findAll(".el-form-item")
      .find((node: any) => node.get(".el-form-item__label").text() === label)!;
  }

  // 按钮就挂在目标元素这一项里，不是工具栏上的全局入口
  const opener = item("目标元素")
    .findAll("button")
    .find((node: any) => node.text() === "打开元素库")!;
  expect(opener).toBeTruthy();

  await opener.trigger("click");
  await flushPromises();
  expect(wrapper.emitted("library")).toHaveLength(1);
  // 只是请工作台开抽屉：步骤、已选元素、页面筛选都不该被改
  expect((wrapper.vm as any).activeStep.element_id).toBe(5);
  expect(item("目标元素").text()).toContain("#apply-submit");
  expect(item("所属页面").text()).toContain("申请页");
  wrapper.unmount();
});

test("没有元素库入口的步骤界面不出现「打开元素库」", async () => {
  const rows = [
    { step_no: 1, keyword_code: "CLICK", enabled: true, element_id: null, params: {} },
  ];
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: rows };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "CLICK", enabled: true, schema: {} }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: { caseId: 1, projectId: 1, elements: [], states: [], secrets: [] },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  const texts = wrapper.findAll("button").map((node: any) => node.text());
  expect(texts).not.toContain("打开元素库");
  wrapper.unmount();
});

test("打开页面可以从已启用页面里搜索选择，保存的仍是页面键", async () => {
  const pages = [
    { id: 1, name: "设备台账", page_key: "asset.device", enabled: true },
    { id: 2, name: "人员台账", page_key: "asset.person", enabled: true },
    { id: 3, name: "已停用页面", page_key: "asset.old", enabled: false },
  ];
  const schema = {
    type: "object",
    properties: { page: { type: "string" } },
    required: ["page"],
  };
  const row = {
    step_no: 1,
    keyword_code: "OPEN_PAGE",
    enabled: true,
    element_id: null,
    params: { page: "" },
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
  };
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: [row] };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "OPEN_PAGE", enabled: true, schema }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements: [],
      states: [],
      secrets: [],
      pages,
    },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  function item(label: string) {
    return wrapper
      .get('[aria-label="步骤详情"]')
      .findAll(".el-form-item")
      .find((node: any) => node.get(".el-form-item__label").text() === label)!;
  }
  function visibleOptions() {
    const shown = Array.from(
      document.querySelectorAll<HTMLElement>(".el-select__popper"),
    ).filter((node) => node.style.display !== "none");
    const root = shown[shown.length - 1];
    return root
      ? Array.from(root.querySelectorAll<HTMLElement>(".el-select-dropdown__item"))
      : [];
  }

  const pageItem = item("页面");
  expect(pageItem.find(".el-select").exists()).toBe(true);
  await pageItem.get(".el-select__wrapper").trigger("click");
  await flushPromises();
  const options = visibleOptions();
  const labels = options.map((node) => node.textContent?.trim() || "");
  expect(labels).toContain("设备台账");
  expect(labels).not.toContain("已停用页面");

  const device = options.find(
    (node) => node.textContent?.trim() === "设备台账",
  )!;
  expect(device).toBeTruthy();
  device.click();
  await flushPromises();
  expect(pageItem.text()).toContain("设备台账");

  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "put" && path === "/test-cases/1/steps",
  );
  expect(saved?.[2].steps[0].params.page).toBe("asset.device");
  expect(saved?.[2].steps[0]).not.toHaveProperty("page_id");
  wrapper.unmount();
});

test("历史页面键不在页面列表里时仍回显并原样保存", async () => {
  const pages = [
    { id: 1, name: "设备台账", page_key: "asset.device", enabled: true },
  ];
  const schema = {
    type: "object",
    properties: { page: { type: "string" } },
    required: ["page"],
  };
  const row = {
    step_no: 1,
    keyword_code: "OPEN_PAGE",
    enabled: true,
    element_id: null,
    params: { page: "legacy.page" },
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
  };
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: [row] };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "OPEN_PAGE", enabled: true, schema }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements: [],
      states: [],
      secrets: [],
      pages,
    },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  const pageItem = wrapper
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "页面")!;
  expect(pageItem.find(".el-select").exists()).toBe(true);
  expect(pageItem.text()).toContain("legacy.page");

  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "put" && path === "/test-cases/1/steps",
  );
  expect(saved?.[2].steps[0].params.page).toBe("legacy.page");
  wrapper.unmount();
});

test("没有页面列表时打开页面仍用文本框手填页面键", async () => {
  const schema = {
    type: "object",
    properties: { page: { type: "string" } },
    required: ["page"],
  };
  const row = {
    step_no: 1,
    keyword_code: "OPEN_PAGE",
    enabled: true,
    element_id: null,
    params: { page: "asset.manual" },
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
  };
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: [row] };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "OPEN_PAGE", enabled: true, schema }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements: [],
      states: [],
      secrets: [],
    },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  const pageItem = wrapper
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "页面")!;
  expect(pageItem.find(".el-select").exists()).toBe(false);
  const input = pageItem.get("input");
  expect((input.element as HTMLInputElement).value).toBe("asset.manual");
  await input.setValue("asset.manual2");

  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "put" && path === "/test-cases/1/steps",
  );
  expect(saved?.[2].steps[0].params.page).toBe("asset.manual2");
  wrapper.unmount();
});

test("登录角色可以从候选里搜索选择，保存的仍是 role_key 且不展示凭据", async () => {
  const roles = [
    { role_key: "reviewer", secret_name: "reviewer-credential" },
    { role_key: "lab_manager", secret_name: "lab-manager-credential" },
  ];
  const schema = {
    type: "object",
    properties: { role: { type: "string" } },
    required: ["role"],
  };
  const row = {
    step_no: 1,
    keyword_code: "LOGIN",
    enabled: true,
    element_id: null,
    params: { role: "" },
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
  };
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: [row] };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "LOGIN", enabled: true, schema }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements: [],
      states: [],
      secrets: [],
      roles,
    },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  function item(label: string) {
    return wrapper
      .get('[aria-label="步骤详情"]')
      .findAll(".el-form-item")
      .find((node: any) => node.get(".el-form-item__label").text() === label)!;
  }
  function visibleOptions() {
    const shown = Array.from(
      document.querySelectorAll<HTMLElement>(".el-select__popper"),
    ).filter((node) => node.style.display !== "none");
    const root = shown[shown.length - 1];
    return root
      ? Array.from(root.querySelectorAll<HTMLElement>(".el-select-dropdown__item"))
      : [];
  }

  const roleItem = item("角色");
  expect(roleItem.find(".el-select").exists()).toBe(true);
  await roleItem.get(".el-select__wrapper").trigger("click");
  await flushPromises();

  const options = visibleOptions();
  const labels = options.map((node) => node.textContent?.trim() || "");
  expect(labels).toContain("reviewer");
  expect(labels).toContain("lab_manager");
  expect(labels.join(" ")).not.toContain("credential");
  expect(labels.join(" ")).not.toContain("secret");

  options.find((node) => node.textContent?.trim() === "reviewer")!.click();
  await flushPromises();
  expect(roleItem.text()).toContain("reviewer");

  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "put" && path === "/test-cases/1/steps",
  );
  expect(saved?.[2].steps[0].params.role).toBe("reviewer");
  expect(saved?.[2].steps[0].params).not.toHaveProperty("secret_name");
  wrapper.unmount();
});

test("历史角色不在候选里时仍回显并原样保存", async () => {
  const schema = {
    type: "object",
    properties: { role: { type: "string" } },
    required: ["role"],
  };
  const row = {
    step_no: 1,
    keyword_code: "LOGIN",
    enabled: true,
    element_id: null,
    params: { role: "legacy_reviewer" },
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
  };
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: [row] };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "LOGIN", enabled: true, schema }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements: [],
      states: [],
      secrets: [],
      roles: ["reviewer"],
    },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  const roleItem = wrapper
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "角色")!;
  expect(roleItem.find(".el-select").exists()).toBe(true);
  expect(roleItem.text()).toContain("legacy_reviewer");

  await roleItem.get(".el-select__wrapper").trigger("click");
  await flushPromises();
  const shown = Array.from(
    document.querySelectorAll<HTMLElement>(".el-select__popper"),
  ).filter((node) => node.style.display !== "none");
  const labels = Array.from(
    shown[shown.length - 1].querySelectorAll<HTMLElement>(".el-select-dropdown__item"),
  ).map((node) => node.textContent?.trim() || "");
  expect(labels).toContain("legacy_reviewer");

  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "put" && path === "/test-cases/1/steps",
  );
  expect(saved?.[2].steps[0].params.role).toBe("legacy_reviewer");
  wrapper.unmount();
});

test("没有角色候选时登录角色仍用文本框手填", async () => {
  const schema = {
    type: "object",
    properties: { role: { type: "string" } },
    required: ["role"],
  };
  const row = {
    step_no: 1,
    keyword_code: "LOGIN",
    enabled: true,
    element_id: null,
    params: { role: "reviewer" },
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
  };
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: [row] };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "LOGIN", enabled: true, schema }] };
    return { items: [] };
  });
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements: [],
      states: [],
      secrets: [],
    },
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();

  const roleItem = wrapper
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "角色")!;
  expect(roleItem.find(".el-select").exists()).toBe(false);
  const input = roleItem.get("input");
  expect((input.element as HTMLInputElement).value).toBe("reviewer");
  await input.setValue("manual_role");

  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const saved = api.mock.calls.find(
    ([method, path]) => method === "put" && path === "/test-cases/1/steps",
  );
  expect(saved?.[2].steps[0].params.role).toBe("manual_role");
  wrapper.unmount();
});

function savedRows() {
  return [
    {
      id: 13,
      case_id: 1,
      created_at: "2026-12-12T00:00:00Z",
      updated_at: "2026-12-12T00:00:00Z",
      step_no: 1,
      keyword_code: "OPEN_PAGE",
      enabled: true,
      element_id: null,
      precondition_state_id: null,
      expected_state_id: null,
      timeout_ms: null,
      params: { page: "asset.device" },
    },
  ];
}

function mockSaveApi(failPut = false) {
  api.mockClear();
  const schema = {
    type: "object",
    properties: { page: { type: "string" } },
    required: ["page"],
  };
  api.mockImplementation(async (method: string, path: string, data: any) => {
    if (method === "put" && failPut) throw new Error("write failed");
    if (method !== "get") return data;
    if (path === "/test-cases/1/steps") return { steps: savedRows() };
    if (path === "/test-cases/2/steps")
      return { steps: [{ ...savedRows()[0], params: { page: "asset.other" } }] };
    if (path.startsWith("/keywords"))
      return { items: [{ code: "OPEN_PAGE", enabled: true, schema }] };
    return { items: [] };
  });
}

async function mountSavedEditor() {
  const wrapper = mount(StepEditor, {
    props: {
      caseId: 1,
      projectId: 1,
      elements: [],
      states: [],
      secrets: [],
    },
    global: { plugins: [ElementPlus] },
  });
  await flushPromises();
  return wrapper;
}

async function clickSave(wrapper: any) {
  await wrapper
    .findAll("button")
    .find((node: any) => node.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
}

test("手动保存成功后显示步骤已保存，且不再弹相同的成功提示", async () => {
  mockSaveApi();
  const success = vi.spyOn(ElMessage, "success").mockReturnValue({} as any);
  const wrapper = await mountSavedEditor();

  await clickSave(wrapper);

  expect(wrapper.get(".saved-hint").text()).toBe("步骤已保存");
  const [, , payload] = api.mock.calls.find(([, path]) => path.startsWith("/steps/validate"))!;
  for (const key of ["id", "case_id", "created_at", "updated_at"])
    expect(payload.steps[0]).not.toHaveProperty(key);
  expect(success).not.toHaveBeenCalled();
  success.mockRestore();
  wrapper.unmount();
});

test("手动保存成功后继续修改步骤会清除已保存提示", async () => {
  mockSaveApi();
  const wrapper = await mountSavedEditor();
  await clickSave(wrapper);
  expect(wrapper.find(".saved-hint").exists()).toBe(true);

  const pageItem = wrapper
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "页面")!;
  await pageItem.get("input").setValue("asset.changed");

  expect(wrapper.find(".saved-hint").exists()).toBe(false);
  wrapper.unmount();
});

test("手动保存失败时保留错误提示，不显示已保存", async () => {
  mockSaveApi(true);
  const error = vi.spyOn(ElMessage, "error").mockReturnValue({} as any);
  const wrapper = await mountSavedEditor();

  await clickSave(wrapper);

  expect(wrapper.find(".saved-hint").exists()).toBe(false);
  expect(error).toHaveBeenCalledWith("validation error");
  error.mockRestore();
  wrapper.unmount();
});

test("切换用例会清除已保存提示", async () => {
  mockSaveApi();
  const wrapper = await mountSavedEditor();
  await clickSave(wrapper);
  expect(wrapper.find(".saved-hint").exists()).toBe(true);

  await wrapper.setProps({ caseId: 2 });
  await flushPromises();

  expect(wrapper.find(".saved-hint").exists()).toBe(false);
  wrapper.unmount();
});
