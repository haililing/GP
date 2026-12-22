import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus, { ElMessageBox } from "element-plus";
import { expect, test, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import Workspace from "./Workspace.vue";
import StepEditor from "../components/StepEditor.vue";

const mocks = vi.hoisted(() => ({ api: vi.fn(), all: vi.fn() }));
vi.mock("../api", () => ({
  ...mocks,
  http: {},
  download: vi.fn(),
  errorMessage: () => "请求失败",
}));
vi.mock("../session", () => ({
  useSession: () => ({ user: { id: 1, role: "tester" } }),
}));

test("keeps another project's environment out of the form during and after an unsuccessful switch", async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { template: "<div />" } }],
  });
  await router.push("/?project=1&tab=environment");
  mocks.all.mockImplementation(async (path: string) =>
    path === "/projects"
      ? [
          { id: 1, name: "原项目", role: "owner", enabled: true },
          { id: 2, name: "目标项目", role: "owner", enabled: true },
        ]
      : [],
  );
  let rejectEnvironment: (error: Error) => void = () => {};
  const targetEnvironment = new Promise((_, reject) => {
    rejectEnvironment = reject;
  });
  mocks.api.mockImplementation(async (_method: string, path: string) => {
    if (path === "/projects/1/environment")
      return { base_url: "https://example.invalid", allowed_origins: ["https://example.invalid"] };
    if (path === "/projects/2/environment") return targetEnvironment;
    return { items: [] };
  });
  const wrapper = mount(Workspace, { global: { plugins: [router, ElementPlus] } });
  await flushPromises();
  expect(wrapper.text()).toContain("保存环境");
  expect(wrapper.findAll("input").some((input) => input.element.value === "https://example.invalid")).toBe(true);

  await router.replace("/?project=2&tab=environment");
  await flushPromises();
  expect(wrapper.text()).not.toContain("保存环境");
  expect(wrapper.findAll("input").some((input) => input.element.value === "https://example.invalid")).toBe(false);

  rejectEnvironment(new Error("unavailable"));
  await flushPromises();
  expect(wrapper.text()).toContain("当前项目配置加载失败");
  expect(wrapper.text()).not.toContain("保存环境");
  expect(mocks.api.mock.calls.every(([method]) => method === "get")).toBe(true);
  wrapper.unmount();
});

type CaseRow = {
  id: number;
  project_id: number;
  name: string;
  description: string;
  enabled: boolean;
  requires: string[];
  mutates: boolean;
  snapshot_code: string | null;
  dataset_id: number | null;
  step_count: number;
  enabled_step_count: number;
  sections: unknown[];
};

const hiddenCaseSettings: CaseRow = {
  id: 41,
  project_id: 1,
  name: "设备借用",
  description: "旧说明",
  enabled: true,
  requires: ["module.loan"],
  mutates: true,
  snapshot_code: "S1_after_login",
  dataset_id: null,
  step_count: 0,
  enabled_step_count: 0,
  sections: [],
};

async function mountCaseWorkspace() {
  mocks.api.mockClear();
  mocks.all.mockClear();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { template: "<div />" } }],
  });
  await router.push("/?project=1&tab=cases");
  mocks.all.mockImplementation(async (path: string) => {
    if (path === "/projects") return [{ id: 1, name: "A", role: "owner", enabled: true }];
    if (path === "/test-cases?project_id=1") return [hiddenCaseSettings];
    return [];
  });
  mocks.api.mockImplementation(async (method: string, path: string) => {
    if (method === "get" && path === "/projects/1/environment")
      return { base_url: "http://127.0.0.1", allowed_origins: ["http://127.0.0.1"], description: "" };
    if (method === "get" && path === "/projects/1/profile") return { capabilities: [] };
    if (method === "patch" || method === "post") return { ...hiddenCaseSettings };
    return { items: [] };
  });
  const wrapper = mount(Workspace, {
    attachTo: document.body,
    global: { plugins: [router, ElementPlus] },
  });
  await flushPromises();
  return wrapper;
}

function caseDialog() {
  const dialog = document.querySelector<HTMLElement>(".el-dialog");
  if (!dialog) throw new Error("用例弹窗没有打开");
  const save = Array.from(
    dialog.querySelectorAll<HTMLElement>(".el-dialog__footer button"),
  ).find((node) => node.textContent?.trim() === "保存用例");
  if (!save) throw new Error("没找到保存按钮");
  return { dialog, save };
}

test("编辑用例只改名称/说明/启用，三项旧配置按原值带回 PATCH", async () => {
  const wrapper = await mountCaseWorkspace();
  const row = wrapper.get("tbody tr");
  const trigger = row.get('button[aria-label="设备借用的更多操作"]');
  await trigger.trigger("click");
  await vi.waitFor(() => expect(trigger.attributes("aria-expanded")).toBe("true"));
  const menu = document.querySelector(
    `[role="menu"][aria-labelledby="${trigger.attributes("id")}"]`,
  )!;
  const edit = Array.from(menu.querySelectorAll<HTMLElement>('[role="menuitem"]')).find(
    (node) => node.textContent?.trim() === "编辑用例",
  )!;
  edit.click();
  await flushPromises();

  const { dialog, save } = caseDialog();
  expect(dialog.textContent).toContain("编辑用例");
  expect(dialog.textContent).toContain("说明");
  expect(dialog.textContent).not.toContain("会写数据");
  expect(dialog.textContent).not.toContain("场景快照");
  expect(dialog.textContent).not.toContain("能力要求");

  save.click();
  await flushPromises();

  const patch = mocks.api.mock.calls.find(([method]) => method === "patch");
  expect(patch?.[1]).toBe("/test-cases/41");
  expect(patch?.[2]).toMatchObject({
    name: "设备借用",
    description: "旧说明",
    enabled: true,
    requires: ["module.loan"],
    mutates: true,
    snapshot_code: "S1_after_login",
    dataset_id: null,
  });
  wrapper.unmount();
});

test("新建用例沿用既有默认值，弹窗不再出现三项旧配置", async () => {
  const wrapper = await mountCaseWorkspace();
  const create = wrapper.findAll("button").find((node) => node.text() === "＋ 新建用例")!;
  await create.trigger("click");
  await flushPromises();

  const { dialog, save } = caseDialog();
  expect(dialog.textContent).toContain("新建用例");
  expect(dialog.textContent).not.toContain("会写数据");
  expect(dialog.textContent).not.toContain("场景快照");
  expect(dialog.textContent).not.toContain("能力要求");

  save.click();
  await flushPromises();

  const post = mocks.api.mock.calls.find(
    ([method, path]) => method === "post" && path === "/test-cases",
  );
  expect(post?.[2]).toMatchObject({
    project_id: 1,
    requires: [],
    mutates: false,
    snapshot_code: null,
    dataset_id: null,
    enabled: true,
  });
  wrapper.unmount();
});

type RunCase = CaseRow;

const runCase = (id: number, name: string, enabled = true): RunCase => ({
  id,
  project_id: 1,
  name,
  description: "",
  enabled,
  requires: [],
  mutates: false,
  snapshot_code: null,
  dataset_id: null,
  step_count: 1,
  enabled_step_count: 1,
  sections: [],
});

async function mountRunWorkspace(seed: RunCase[], extraProjects: any[] = []) {
  mocks.api.mockClear();
  mocks.all.mockClear();
  const rows = [...seed];
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", component: { template: "<div />" } },
      { path: "/tasks/:taskId", name: "task-detail", component: { template: "<div />" } },
    ],
  });
  await router.push("/?project=1&tab=tasks");
  mocks.all.mockImplementation(async (path: string) => {
    if (path === "/projects")
      return [{ id: 1, name: "A", role: "owner", enabled: true }, ...extraProjects];
    if (path === "/test-cases?project_id=1") return rows;
    return [];
  });
  mocks.api.mockImplementation(async (method: string, path: string, payload?: any) => {
    if (method === "get" && path === "/projects/1/environment")
      return { base_url: "http://127.0.0.1", allowed_origins: ["http://127.0.0.1"], description: "" };
    if (method === "get" && path === "/projects/1/profile") return { capabilities: [] };
    if (method === "post" && path === "/test-cases") {
      // 保存后 load() 会重拉列表：新行必须真的进列表，否则"追加到末尾"只是内存里的假象
      const created = {
        ...runCase(13, payload.name || "新用例", payload.enabled),
        step_count: 0,
        enabled_step_count: 0,
      };
      rows.push(created);
      return created;
    }
    if (method === "post" && path === "/tasks") return { id: 77 };
    if (method === "post" && path === "/tasks/77/submit") return { id: 77 };
    return { items: [] };
  });
  const wrapper = mount(Workspace, {
    attachTo: document.body,
    global: { plugins: [router, ElementPlus] },
  });
  await flushPromises();
  return { wrapper, rows, router };
}

function selectedOrder(wrapper: any) {
  // li 里还挂着「编排步骤」按钮，取名字只看 .case-name
  return wrapper.findAll(".selected-case-order .case-name").map((node: any) => node.text());
}

function runBoxButton(wrapper: any) {
  const button = wrapper
    .get(".run-box")
    .findAll("button")
    .find((node: any) => node.text() === "＋ 新建用例");
  if (!button) throw new Error("执行页没有「＋ 新建用例」");
  return button;
}

async function fillCaseName(name: string) {
  const { dialog } = caseDialog();
  const input = dialog.querySelector<HTMLInputElement>(".el-input__inner")!;
  input.value = name;
  input.dispatchEvent(new Event("input"));
  await flushPromises();
  return dialog;
}

function submitButton(wrapper: any) {
  const button = wrapper
    .get(".run-box")
    .findAll("button")
    .find((node: any) => node.text() === "提交执行 →");
  if (!button) throw new Error("执行页没有「提交执行」");
  return button;
}

test("提交执行固定带 restore_after_task，用例顺序与视口原样提交", async () => {
  const { wrapper, router } = await mountRunWorkspace([
    runCase(11, "用例甲"),
    runCase(12, "用例乙"),
  ]);
  // 顺序故意不是 id 升序：提交要按用户选择的顺序，不能排序
  (wrapper.vm as any).selectedCases = [12, 11];
  (wrapper.vm as any).selectedViewports = ["390x844", "1440x900"];
  await flushPromises();

  expect(wrapper.text()).toContain("任务结束后自动恢复测试数据");
  // 只是一行说明，不是开关
  expect(wrapper.get(".run-box").findAll(".el-switch").length).toBe(0);

  await submitButton(wrapper).trigger("click");
  await flushPromises();
  await vi.waitFor(() => {
    expect(
      mocks.api.mock.calls.some(
        ([method, path]) => method === "post" && path === "/tasks/77/submit",
      ),
    ).toBe(true);
  });

  const create = mocks.api.mock.calls.find(
    ([method, path]) => method === "post" && path === "/tasks",
  );
  expect(create?.[2]).toEqual({
    project_id: 1,
    case_ids: [12, 11],
    viewports: ["390x844", "1440x900"],
    restore_after_task: true,
  });
  // 幂等键仍是原路径生成的 UUID，没有被新字段挤掉
  expect(create?.[3]?.["Idempotency-Key"]).toMatch(/^[0-9a-f-]{36}$/);

  const submit = mocks.api.mock.calls.find(
    ([method, path]) => method === "post" && path === "/tasks/77/submit",
  );
  expect(submit?.[2]).toEqual({});
  expect(router.currentRoute.value.path).toBe("/tasks/77");
  wrapper.unmount();
});

test("已选用例的步骤全部停用时标为待编排并阻止提交", async () => {
  const { wrapper } = await mountRunWorkspace([
    runCase(11, "已就绪"),
    { ...runCase(12, "全部停用"), enabled_step_count: 0 },
  ]);
  (wrapper.vm as any).selectedCases = [11, 12];
  await flushPromises();
  const rows = wrapper.findAll(".selected-case-order li");
  expect(rows[0].text()).not.toContain("待编排");
  expect(rows[1].text()).toContain("待编排");
  expect(wrapper.get(".run-readiness").text()).toContain("请先点击「编排步骤」");
  expect(submitButton(wrapper).attributes("disabled")).toBeDefined();
  await submitButton(wrapper).trigger("click");
  expect(mocks.api.mock.calls.some(([method, path]) => method === "post" && path === "/tasks")).toBe(false);
  wrapper.unmount();
});

test("执行页新建并启用：留在执行页，新用例排到已选末尾，已选顺序与视口不动", async () => {
  const { wrapper } = await mountRunWorkspace([runCase(11, "用例甲"), runCase(12, "用例乙")]);
  (wrapper.vm as any).selectedCases = [11, 12];
  (wrapper.vm as any).selectedViewports = ["1440x900", "390x844"];
  await flushPromises();
  expect(selectedOrder(wrapper)).toEqual(["用例甲", "用例乙"]);

  await runBoxButton(wrapper).trigger("click");
  await flushPromises();
  await fillCaseName("新用例");

  caseDialog().save.click();
  await flushPromises();
  await new Promise((resolve) => setTimeout(resolve, 400));

  const post = mocks.api.mock.calls.find(
    ([method, path]) => method === "post" && path === "/test-cases",
  );
  expect(post?.[2]).toMatchObject({ project_id: 1, name: "新用例", enabled: true });
  expect(wrapper.find(".run-box").exists()).toBe(true);
  expect(wrapper.text()).toContain("创建执行任务");
  expect(selectedOrder(wrapper)).toEqual(["用例甲", "用例乙", "新用例"]);
  expect((wrapper.vm as any).selectedViewports).toEqual(["1440x900", "390x844"]);
  wrapper.unmount();
});

test("执行页新建但未启用：只落库，不进入已选", async () => {
  const { wrapper } = await mountRunWorkspace([runCase(11, "用例甲"), runCase(12, "用例乙")]);
  (wrapper.vm as any).selectedCases = [11, 12];
  await flushPromises();

  await runBoxButton(wrapper).trigger("click");
  await flushPromises();
  const dialog = await fillCaseName("未启用用例");
  // 弹窗里的「启用」是 el-checkbox，点原生 input 才会真的翻转 v-model
  const enabledLabel = Array.from(dialog.querySelectorAll<HTMLElement>(".el-checkbox")).find(
    (node) => node.textContent?.trim() === "启用",
  )!;
  enabledLabel.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
  await flushPromises();

  caseDialog().save.click();
  await flushPromises();
  await new Promise((resolve) => setTimeout(resolve, 400));

  const post = mocks.api.mock.calls.find(
    ([method, path]) => method === "post" && path === "/test-cases",
  );
  expect(post?.[2]).toMatchObject({ name: "未启用用例", enabled: false });
  expect(selectedOrder(wrapper)).toEqual(["用例甲", "用例乙"]);
  wrapper.unmount();
});

test("执行页新建后取消：原选择原样保留", async () => {
  const { wrapper } = await mountRunWorkspace([runCase(11, "用例甲"), runCase(12, "用例乙")]);
  (wrapper.vm as any).selectedCases = [11, 12];
  await flushPromises();

  await runBoxButton(wrapper).trigger("click");
  await flushPromises();
  await fillCaseName("不保存的用例");

  const { dialog } = caseDialog();
  const cancel = Array.from(dialog.querySelectorAll<HTMLElement>(".el-dialog__footer button")).find(
    (node) => node.textContent?.trim() === "取消",
  )!;
  cancel.click();
  await flushPromises();
  await new Promise((resolve) => setTimeout(resolve, 400));

  expect(mocks.api.mock.calls.some(([method]) => method === "post")).toBe(false);
  expect(selectedOrder(wrapper)).toEqual(["用例甲", "用例乙"]);
  wrapper.unmount();
});

test("A 的保存还没回来就切到 B：A 的新用例不进 B 的已选", async () => {
  mocks.api.mockClear();
  mocks.all.mockClear();
  const projectACases = [runCase(11, "甲")];
  const projectBCases = [runCase(21, "丙")];
  let releaseSave: (value: any) => void = () => {};
  const pendingSave = new Promise((resolve) => {
    releaseSave = resolve;
  });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { template: "<div />" } }],
  });
  await router.push("/?project=1&tab=tasks");
  mocks.all.mockImplementation(async (path: string) => {
    if (path === "/projects")
      return [
        { id: 1, name: "A", role: "owner", enabled: true },
        { id: 2, name: "B", role: "owner", enabled: true },
      ];
    if (path === "/test-cases?project_id=1") return projectACases;
    if (path === "/test-cases?project_id=2") return projectBCases;
    return [];
  });
  mocks.api.mockImplementation(async (method: string, path: string) => {
    if (method === "get" && path.endsWith("/environment"))
      return { base_url: "http://127.0.0.1", allowed_origins: ["http://127.0.0.1"], description: "" };
    if (method === "get" && path.endsWith("/profile")) return { capabilities: [] };
    if (method === "post" && path === "/test-cases") return pendingSave;
    return { items: [] };
  });
  const wrapper = mount(Workspace, {
    attachTo: document.body,
    global: { plugins: [router, ElementPlus] },
  });
  await flushPromises();

  (wrapper.vm as any).selectedCases = [11];
  await flushPromises();
  expect(selectedOrder(wrapper)).toEqual(["甲"]);

  await runBoxButton(wrapper).trigger("click");
  await flushPromises();
  await fillCaseName("A 新用例");
  caseDialog().save.click();
  await flushPromises();

  // 请求还挂在 A 上，人已经切到 B 并选好 B 的用例
  await router.replace("/?project=2&tab=tasks");
  await flushPromises();
  (wrapper.vm as any).selectedCases = [21];
  await flushPromises();
  expect(selectedOrder(wrapper)).toEqual(["丙"]);

  // 放行 A 的响应：用例落回 A，B 的已选一位不动
  projectACases.push(runCase(13, "A 新用例"));
  releaseSave(runCase(13, "A 新用例"));
  await flushPromises();
  await new Promise((resolve) => setTimeout(resolve, 400));

  expect(selectedOrder(wrapper)).toEqual(["丙"]);
  expect((wrapper.vm as any).selectedCases).toEqual([21]);
  expect(wrapper.text()).toContain("创建执行任务");
  wrapper.unmount();
});

test("执行页已选甲、乙时点乙的「编排步骤」，返回执行后顺序与视口都不变", async () => {
  const { wrapper } = await mountRunWorkspace([runCase(11, "甲"), runCase(12, "乙")]);
  (wrapper.vm as any).selectedCases = [11, 12];
  (wrapper.vm as any).selectedViewports = ["1440x900", "390x844"];
  await flushPromises();
  expect(selectedOrder(wrapper)).toEqual(["甲", "乙"]);

  const rows = wrapper.findAll(".selected-case-order li");
  const stepButton = rows[1].findAll("button").find((node: any) => node.text() === "编排步骤")!;
  await stepButton.trigger("click");
  await flushPromises();

  // 编辑器就是现有那个：标题带用例名，返回按钮按来源改文案
  expect(wrapper.text()).toContain("乙 · 步骤编排");
  const back = wrapper.findAll("button").find((node: any) => node.text() === "返回执行")!;
  expect(back).toBeTruthy();
  expect(mocks.api.mock.calls.some(([, path]) => path === "/test-cases/12/steps")).toBe(true);

  await back.trigger("click");
  await flushPromises();

  expect(wrapper.text()).not.toContain("乙 · 步骤编排");
  expect(selectedOrder(wrapper)).toEqual(["甲", "乙"]);
  expect((wrapper.vm as any).selectedCases).toEqual([11, 12]);
  expect((wrapper.vm as any).selectedViewports).toEqual(["1440x900", "390x844"]);
  expect(wrapper.find(".run-box").exists()).toBe(true);
  wrapper.unmount();
});

test("用例列表进编排，返回仍是用例列表", async () => {
  const wrapper = await mountCaseWorkspace();
  const stepButton = wrapper
    .get("tbody tr")
    .findAll("button")
    .find((node: any) => node.text() === "编排步骤")!;
  await stepButton.trigger("click");
  await flushPromises();

  expect(wrapper.text()).toContain("设备借用 · 步骤编排");
  const back = wrapper.findAll("button").find((node: any) => node.text() === "返回用例")!;
  expect(back).toBeTruthy();
  await back.trigger("click");
  await flushPromises();

  expect(wrapper.text()).not.toContain("设备借用 · 步骤编排");
  expect(wrapper.find("tbody tr").exists()).toBe(true);
  wrapper.unmount();
});


test("切到别的项目就退出上一个项目的步骤编辑器", async () => {
  const { wrapper } = await mountRunWorkspace([runCase(11, "甲")], [
    { id: 2, name: "B", role: "owner", enabled: true },
  ]);
  (wrapper.vm as any).selectedCases = [11];
  await flushPromises();
  await wrapper
    .get(".selected-case-order li")
    .findAll("button")
    .find((node: any) => node.text() === "编排步骤")!
    .trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("甲 · 步骤编排");

  await (wrapper.vm as any).$router.replace("/?project=2&tab=tasks");
  await flushPromises();

  expect(wrapper.text()).not.toContain("步骤编排");
  expect(wrapper.find(".run-box").exists()).toBe(true);
  wrapper.unmount();
});

async function mountStepLibraryWorkspace() {
  mocks.api.mockClear();
  mocks.all.mockClear();
  const pageRows = [{ id: 1, name: "申请页", page_key: "apply", enabled: true }];
  const elementRows: any[] = [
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
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { template: "<div />" } }],
  });
  await router.push("/?project=1&tab=tasks");
  mocks.all.mockImplementation(async (path: string) => {
    if (path === "/projects")
      return [{ id: 1, name: "A", role: "owner", enabled: true }];
    if (path === "/test-cases?project_id=1") return [runCase(11, "甲")];
    if (path === "/projects/1/pages") return pageRows;
    if (path === "/pages/1/elements") return [...elementRows];
    if (path === "/pages/1/states") return [];
    return [];
  });
  mocks.api.mockImplementation(async (method: string, path: string, payload?: any) => {
    if (method === "get" && path === "/projects/1/environment")
      return { base_url: "http://127.0.0.1", allowed_origins: ["http://127.0.0.1"], description: "" };
    if (method === "get" && path === "/projects/1/profile") return { capabilities: [] };
    if (method === "get" && path === "/test-cases/11/steps")
      return {
        steps: [
          { step_no: 1, keyword_code: "CLICK", enabled: true, element_id: 5, params: {} },
        ],
      };
    if (method === "get" && path.startsWith("/keywords"))
      return { items: [{ code: "CLICK", enabled: true, schema: {} }] };
    if (method === "post" && path === "/pages/1/elements") {
      // 抽屉里的「新建元素」走的就是这个入口：真的落库，下一次 load() 才能看到
      const created = { ...payload, id: 91, page_id: 1, enabled: true };
      elementRows.push(created);
      return created;
    }
    return { items: [] };
  });
  const wrapper = mount(Workspace, {
    attachTo: document.body,
    global: { plugins: [router, ElementPlus] },
  });
  await flushPromises();
  return { wrapper, elementRows };
}

function drawerRoot() {
  const nodes = Array.from(document.querySelectorAll<HTMLElement>(".el-drawer")).filter(
    (node) => node.textContent?.includes("资源库"),
  );
  const root = nodes[nodes.length - 1];
  if (!root) throw new Error("资源库抽屉没有打开");
  return root;
}

test("工作台步骤里可开元素库，新增元素后关闭抽屉即可选到，且不动当前步骤与筛选", async () => {
  const { wrapper } = await mountStepLibraryWorkspace();
  (wrapper.vm as any).selectedCases = [11];
  await flushPromises();
  await wrapper
    .get(".selected-case-order li")
    .findAll("button")
    .find((node: any) => node.text() === "编排步骤")!
    .trigger("click");
  await flushPromises();
  await wrapper.get(".step-row").trigger("click");
  await flushPromises();

  const editor = wrapper.findComponent(StepEditor);
  expect((editor.vm as any).activeStep.element_id).toBe(5);
  expect(editor.text()).toContain("申请页");
  // 尚未保存的改动：抽屉开关不该把它冲掉
  (editor.vm as any).activeStep.timeout_ms = 4321;

  await editor
    .findAll("button")
    .find((node: any) => node.text() === "打开元素库")!
    .trigger("click");
  await flushPromises();

  // 抽屉直接落在元素页，不是默认的页面页
  expect(drawerRoot().textContent).toContain("＋ 新建元素");
  expect((wrapper.vm as any).assetDrawer).toBe(true);
  expect((editor.vm as any).activeStep.element_id).toBe(5);

  const create = Array.from(
    drawerRoot().querySelectorAll<HTMLElement>(".el-table button, .el-button"),
  ).find((node) => node.textContent?.trim() === "＋ 新建元素")!;
  create.click();
  await flushPromises();
  (wrapper.vm as any).form.name = "审核通过";
  (wrapper.vm as any).form.locator_value = "#approve";
  await flushPromises();

  const dialog = document.querySelector<HTMLElement>(".el-dialog")!;
  const save = Array.from(
    dialog.querySelectorAll<HTMLElement>(".el-dialog__footer button"),
  ).find((node) => node.textContent?.trim() === "保存元素")!;
  save.click();
  await flushPromises();
  await new Promise((resolve) => setTimeout(resolve, 50));

  const post = mocks.api.mock.calls.find(
    ([method, path]) => method === "post" && path === "/pages/1/elements",
  ) as any[] | undefined;
  // 页面在路径里（/pages/1/elements），载荷里不该再出现 page_id
  expect(post?.[2]).toMatchObject({ name: "审核通过", locator_value: "#approve" });
  expect(post?.[2]).not.toHaveProperty("page_id");

  await Array.from(drawerRoot().querySelectorAll<HTMLElement>(".drawer-bar button"))
    .find((node) => node.textContent?.trim() === "关闭")!
    .click();
  await flushPromises();

  expect((wrapper.vm as any).assetDrawer).toBe(false);
  // 步骤编辑器没被重挂：选中步骤、未保存输入、页面筛选都还在
  expect(wrapper.find(".step-detail").exists()).toBe(true);
  expect((editor.vm as any).activeStep.element_id).toBe(5);
  expect((editor.vm as any).activeStep.timeout_ms).toBe(4321);
  expect(editor.text()).toContain("申请页");

  await editor
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "目标元素")!
    .get(".el-select__wrapper")
    .trigger("click");
  await flushPromises();
  const popups = Array.from(
    document.querySelectorAll<HTMLElement>(".el-select__popper"),
  ).filter((node) => node.style.display !== "none");
  const optionTexts = Array.from(
    popups[popups.length - 1].querySelectorAll<HTMLElement>(".el-select-dropdown__item"),
  ).map((node) => node.textContent || "");
  expect(optionTexts.some((text) => text.includes("#approve"))).toBe(true);
  wrapper.unmount();
});

const loginSchema = {
  type: "object",
  properties: { role: { type: "string" } },
  required: ["role"],
};

function loginStep(role: string) {
  return {
    step_no: 1,
    keyword_code: "LOGIN",
    enabled: true,
    element_id: null,
    params: { role },
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
  };
}

async function mountRoleWorkspace(options: { failRoles?: boolean } = {}) {
  mocks.api.mockClear();
  mocks.all.mockClear();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { template: "<div />" } }],
  });
  await router.push("/?project=1&tab=tasks");
  const roleRows: Record<number, any[]> = {
    1: [
      { id: 1, role_key: "reviewer", secret_name: "reviewer-credential" },
      { id: 2, role_key: "lab_manager", secret_name: "lab-manager-credential" },
    ],
    2: [{ id: 3, role_key: "auditor", secret_name: "auditor-credential" }],
  };
  const projectCases: Record<number, RunCase[]> = {
    1: [runCase(11, "甲")],
    2: [{ ...runCase(21, "乙"), project_id: 2 }],
  };
  mocks.all.mockImplementation(async (path: string) => {
    if (path === "/projects")
      return [
        { id: 1, name: "A", role: "owner", enabled: true },
        { id: 2, name: "B", role: "owner", enabled: true },
      ];
    if (path === "/test-cases?project_id=1") return projectCases[1];
    if (path === "/test-cases?project_id=2") return projectCases[2];
    if (path === "/projects/1/pages" || path === "/projects/2/pages") return [];
    if (path === "/projects/1/roles") {
      if (options.failRoles) throw new Error("roles unavailable");
      return roleRows[1];
    }
    if (path === "/projects/2/roles") return roleRows[2];
    return [];
  });
  mocks.api.mockImplementation(async (method: string, path: string, payload?: any) => {
    if (method === "get" && /^\/projects\/[12]\/environment$/.test(path))
      return { base_url: "http://127.0.0.1", allowed_origins: ["http://127.0.0.1"], description: "" };
    if (method === "get" && /^\/projects\/[12]\/profile$/.test(path))
      return { capabilities: [] };
    const steps = path.match(/^\/test-cases\/(\d+)\/steps$/);
    if (method === "get" && steps)
      return { steps: [loginStep(steps[1] === "21" ? "auditor" : "reviewer")] };
    if (method === "put" && steps) return payload;
    if (method === "post" && path.startsWith("/steps/validate")) return payload;
    if (method === "get" && path.startsWith("/keywords"))
      return { items: [{ code: "LOGIN", enabled: true, schema: loginSchema }] };
    return { items: [] };
  });
  const wrapper = mount(Workspace, {
    attachTo: document.body,
    global: { plugins: [router, ElementPlus] },
  });
  await flushPromises();
  return { wrapper, router };
}

test.each(["返回执行", "切换页签", "切换项目"])("未保存时%s先确认，取消保留原编辑器", async (action) => {
  const confirmation = vi.spyOn(ElMessageBox, "confirm");
  const { wrapper } = await mountRoleWorkspace();
  const button = (label: string) => wrapper.findAll("button").find((item) => item.text() === label)!;
  async function leave() {
    if (action !== "切换项目") {
      await button(action === "切换页签" ? "用例" : "返回执行").trigger("click");
      return;
    }
    const switcher = wrapper.get(".project-switcher");
    await switcher.get(".el-select__wrapper").trigger("click");
    await flushPromises();
    const listbox = document.getElementById(switcher.get("input").attributes("aria-controls")!);
    const option = Array.from(listbox!.querySelectorAll<HTMLElement>('[role="option"]'))
      .find((item) => item.textContent?.trim() === "B · #2")!;
    option.click();
  }
  try {
    (wrapper.vm as any).selectedCases = [11];
    await flushPromises();
    await button("编排步骤").trigger("click");
    await flushPromises();
    await button("添加步骤").trigger("click");

    confirmation.mockRejectedValueOnce("cancel");
    await leave();
    await flushPromises();
    expect(confirmation).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain("甲 · 步骤编排");
    expect(wrapper.get(".step-editor").text()).toContain("2 步");
    expect(wrapper.get(".project-switcher").text()).toContain("A · #1");

    confirmation.mockResolvedValueOnce("confirm" as never);
    await leave();
    await flushPromises();
    expect(confirmation).toHaveBeenCalledTimes(2);
    expect(wrapper.find(".step-editor").exists()).toBe(false);
    if (action === "切换项目") expect(wrapper.get(".project-switcher").text()).toContain("B · #2");
  } finally {
    confirmation.mockRestore();
    wrapper.unmount();
  }
});

test("启用步骤并保存后可以直接返回，立即解除待编排", async () => {
  const confirmation = vi.spyOn(ElMessageBox, "confirm").mockRejectedValue("cancel");
  const { wrapper } = await mountRoleWorkspace();
  const button = (label: string) => wrapper.findAll("button").find((item) => item.text() === label)!;
  try {
    (wrapper.vm as any).cases[0].enabled_step_count = 0;
    (wrapper.vm as any).selectedCases = [11];
    await flushPromises();
    expect(submitButton(wrapper).attributes("disabled")).toBeDefined();

    await button("编排步骤").trigger("click");
    await flushPromises();
    const toggle = wrapper.get('[role="switch"]');
    await toggle.trigger("click");
    await toggle.trigger("click");
    await button("校验并保存步骤").trigger("click");
    await flushPromises();
    expect(wrapper.get(".saved-hint").text()).toBe("步骤已保存");
    await button("返回执行").trigger("click");
    await flushPromises();

    expect(confirmation).not.toHaveBeenCalled();
    expect(wrapper.text()).not.toContain("待编排");
    expect(submitButton(wrapper).attributes("disabled")).toBeUndefined();
  } finally {
    confirmation.mockRestore();
    wrapper.unmount();
  }
});

test("工作台只把当前项目的 role_key 传给编辑器，切换项目后旧候选不残留", async () => {
  const { wrapper, router } = await mountRoleWorkspace();
  (wrapper.vm as any).selectedCases = [11];
  await flushPromises();
  await wrapper
    .get(".selected-case-order li")
    .findAll("button")
    .find((node: any) => node.text() === "编排步骤")!
    .trigger("click");
  await flushPromises();

  const editor = wrapper.findComponent(StepEditor);
  expect(editor.props("roles")).toEqual(["reviewer", "lab_manager"]);
  expect(editor.text()).not.toContain("credential");
  const roleItem = editor
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "角色")!;
  expect(roleItem.find(".el-select").exists()).toBe(true);

  await router.replace("/?project=2&tab=tasks");
  await vi.waitFor(() => {
    expect((wrapper.vm as any).loginRoles).toEqual(["auditor"]);
  });
  expect(wrapper.text()).not.toContain("步骤编排");

  (wrapper.vm as any).selectedCases = [21];
  await flushPromises();
  await wrapper
    .get(".selected-case-order li")
    .findAll("button")
    .find((node: any) => node.text() === "编排步骤")!
    .trigger("click");
  await flushPromises();

  const nextEditor = wrapper.findComponent(StepEditor);
  expect(nextEditor.props("roles")).toEqual(["auditor"]);
  expect(nextEditor.text()).not.toContain("reviewer");
  wrapper.unmount();
});

test("角色候选加载失败时登录角色退回文本框，步骤界面仍可用", async () => {
  const { wrapper } = await mountRoleWorkspace({ failRoles: true });
  (wrapper.vm as any).selectedCases = [11];
  await flushPromises();
  await wrapper
    .get(".selected-case-order li")
    .findAll("button")
    .find((node: any) => node.text() === "编排步骤")!
    .trigger("click");
  await flushPromises();

  const editor = wrapper.findComponent(StepEditor);
  expect(editor.props("roles")).toEqual([]);
  expect(wrapper.find(".step-detail").exists()).toBe(true);
  const roleItem = editor
    .get('[aria-label="步骤详情"]')
    .findAll(".el-form-item")
    .find((node: any) => node.get(".el-form-item__label").text() === "角色")!;
  expect(roleItem.find(".el-select").exists()).toBe(false);
  expect((roleItem.get("input").element as HTMLInputElement).value).toBe("reviewer");

  // 角色候选取不到只影响这一个字段，步骤本身仍可编辑
  (editor.vm as any).activeStep.timeout_ms = 4321;
  expect((editor.vm as any).activeStep.timeout_ms).toBe(4321);
  wrapper.unmount();
});

