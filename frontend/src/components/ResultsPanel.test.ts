import { expect, test, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
import ElementPlus from "element-plus";
import ResultsPanel from "./ResultsPanel.vue";

const mocks = vi.hoisted(() => ({ api: vi.fn(), all: vi.fn(), get: vi.fn() }));
vi.mock("../api", () => ({
  ...mocks,
  http: { get: mocks.get },
  download: vi.fn(),
  errorMessage: () => "request failed",
}));
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

test("report deep link restores frozen step, distinguishes lifecycle and filters associated logs", async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/tasks/:taskId", component: { template: "<div />" } }],
  });
  await router.push("/tasks/9?from=workspace&project=17&case=4&step=12");
  const counts = {
    total: 1,
    pass: 0,
    fail: 1,
    skipped: 0,
    interrupted: 0,
    pending: 0,
    running: 0,
    completed: 1,
    pass_rate: 0,
    fail_rate: 1,
  };
  mocks.api.mockResolvedValue({
    task: {
      id: 9,
      status: "COMPLETED",
      kind: "TEST_RUN",
      run_id: "frozen-run",
    },
    summary: { cases: counts, steps: counts, conclusion: "FAIL", final: true },
    cases: [
      {
        id: 4,
        case_no: 1,
        case_name: "Frozen case",
        case_run_id: "case-run",
        status: "FAIL",
        steps: [
          {
            id: 12,
            step_no: 1,
            status: "FAIL",
            keyword_code: "ASSERT",
            snapshot: {
              element: { name: "Frozen element", locator_value: "#old" },
            },
            evidence: {
              assertion: { kind: "visible", expected: null, actual: { visible: false, match_count: 0 }, passed: false },
            },
            screenshot_status: "UNAVAILABLE",
            screenshot_reason: "browser lost",
          },
        ],
      },
    ],
  });
  mocks.all.mockResolvedValue([
    { id: 1, event: "TASK_STARTED", message: "task-only", details: {} },
    {
      id: 2,
      event: "STEP_FAIL",
      message: "selected-step-log",
      case_result_id: 4,
      step_result_id: 12,
      details: {},
    },
  ]);
  const wrapper = mount(ResultsPanel, {
    props: { taskId: 9 },
    global: { plugins: [router, ElementPlus] },
  });
  await flushPromises();
  expect(wrapper.text()).toContain("FAIL");
  expect(wrapper.text()).toContain("COMPLETED");
  const firstFailure = wrapper.get('[data-testid="first-failed-step"]');
  expect(firstFailure.text()).toContain("首个失败步骤");
  expect(firstFailure.text()).toContain("预期「Frozen element」应可见");
  expect(firstFailure.text()).toContain("实测未找到元素");
  expect(firstFailure.element.compareDocumentPosition(wrapper.get('[aria-label="用例统计"]').element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(wrapper.find(".focused-step").text()).toContain("Frozen element");
  expect(wrapper.find(".focused-step").text()).toContain("#old");
  expect(wrapper.findAll(".log-row")).toHaveLength(1);
  expect(wrapper.find(".log-row").text()).toContain("selected-step-log");
  await wrapper
    .findAll("button")
    .find((b) => b.text() === "全部任务日志")!
    .trigger("click");
  await flushPromises();
  expect(wrapper.findAll(".log-row")).toHaveLength(2);
  expect(router.currentRoute.value.fullPath).toBe("/tasks/9?from=workspace&project=17");
  wrapper.unmount();
});

test("lists repeated cases by round and opens the selected round's evidence", async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/tasks/:taskId", component: { template: "<div />" } }],
  });
  await router.push("/tasks/5?from=monitor&project=17");
  mocks.all.mockResolvedValue([]);
  mocks.api.mockResolvedValue({
    task: { id: 5, kind: "TEST_RUN", status: "COMPLETED", repeat_count: 2 },
    summary: {
      conclusion: "FAIL", final: true,
      cases: { total: 2, pass: 1, fail: 1, skipped: 0, interrupted: 0, pass_rate: 0.5, fail_rate: 0.5 },
      steps: { total: 0, pass: 0, fail: 0, skipped: 0, interrupted: 0 },
    },
    cases: [
      { id: 11, case_no: 1, repeat_no: 2, case_name: "设备借用", status: "FAIL", duration_ms: null, steps: [] },
      { id: 10, case_no: 2, repeat_no: 1, case_name: "设备借用", status: "PASS", duration_ms: 175, steps: [] },
    ],
  });
  const wrapper = mount(ResultsPanel, {
    props: { taskId: 5 },
    global: { plugins: [router, ElementPlus], stubs: { QualityPanel: true } },
  });
  await flushPromises();

  const table = wrapper.get('table[aria-label="用例执行明细"]');
  const rows = table.findAll("tbody tr");
  expect(rows.map((row) => row.findAll("td").map((cell) => cell.text()))).toEqual([
    ["第 1 轮", "设备借用", "通过", "175 ms"],
    ["第 2 轮", "设备借用", "失败", "—"],
  ]);
  await rows[1].get("button").trigger("click");
  await flushPromises();
  expect(router.currentRoute.value.fullPath).toBe("/tasks/5?from=monitor&project=17&case=11");
  await wrapper.get("#result-case-10 .el-collapse-item__header").trigger("click");
  await flushPromises();
  expect(router.currentRoute.value.fullPath).toBe("/tasks/5?from=monitor&project=17&case=10");
  wrapper.unmount();
});

test("waits for data restore, keeps the selected evidence, and stops polling once restored", async () => {
  vi.useFakeTimers();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/tasks/:taskId", component: { template: "<div />" } }],
  });
  await router.push("/tasks/9?case=4&step=12");
  const counts = {
    total: 1, pass: 0, fail: 1, skipped: 0, interrupted: 0,
    pending: 0, running: 0, completed: 1, pass_rate: 0, fail_rate: 1,
  };
  const report = (restore: string) => ({
    task: { id: 9, status: "COMPLETED", kind: "TEST_RUN", run_id: "restore-run" },
    summary: { cases: counts, steps: counts, conclusion: "FAIL", final: true },
    data_restore: { status: restore },
    cases: [{
      id: 4,
      case_no: 1,
      case_name: "等待恢复的用例",
      case_run_id: "restore-case-run",
      status: "FAIL",
      steps: [{
        id: 12,
        step_no: 1,
        status: "FAIL",
        keyword_code: "ASSERT",
        snapshot: { element: { name: "恢复前的元素", locator_value: "#restore" } },
        artifact_id: 77,
        screenshot_status: "AVAILABLE",
      }],
    }],
  });
  mocks.api.mockReset();
  mocks.all.mockReset();
  mocks.get.mockReset();
  mocks.api
    .mockResolvedValueOnce(report("PENDING"))
    .mockResolvedValueOnce(report("RESTORED"));
  mocks.all.mockResolvedValue([{
    id: 2,
    event: "STEP_FAIL",
    message: "selected-step-log",
    case_result_id: 4,
    step_result_id: 12,
    details: {},
  }]);
  mocks.get.mockResolvedValue({ data: new Blob(["png"], { type: "image/png" }) });
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => "blob:evidence"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn(),
  });

  const wrapper = mount(ResultsPanel, {
    props: { taskId: 9 },
    attachTo: document.body,
    global: { plugins: [router, ElementPlus], stubs: { QualityPanel: true } },
  });
  await flushPromises();
  expect(wrapper.get('[aria-label="数据恢复"]').text()).toContain("等待恢复完成");
  expect(wrapper.get(".focused-step").text()).toContain("恢复前的元素");
  expect(wrapper.get(".log-row").text()).toContain("selected-step-log");
  await wrapper
    .findAll("button")
    .find((button) => button.text() === "查看截图")!
    .trigger("click");
  await flushPromises();
  expect(document.querySelector(".el-dialog__title")?.textContent).toContain("执行证据");

  await vi.advanceTimersByTimeAsync(3000);
  await flushPromises();
  expect(mocks.api).toHaveBeenCalledTimes(2);
  expect(wrapper.get('[aria-label="数据恢复"]').text()).toContain("已恢复");
  expect(wrapper.get(".focused-step").text()).toContain("恢复前的元素");
  expect(wrapper.get(".log-row").text()).toContain("selected-step-log");
  expect(document.querySelector(".el-dialog__title")?.textContent).toContain("执行证据");

  await vi.advanceTimersByTimeAsync(3000);
  await flushPromises();
  expect(mocks.api).toHaveBeenCalledTimes(2);
  wrapper.unmount();
  document.body.innerHTML = "";
  vi.useRealTimers();
});

test("restore failure stays separate from the test conclusion and old tasks hide the row", async () => {
  mocks.api.mockReset();
  mocks.all.mockReset();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/tasks/:taskId", component: { template: "<div />" } }],
  });
  await router.push("/tasks/10");
  const counts = {
    total: 1, pass: 1, fail: 0, skipped: 0, interrupted: 0,
    pending: 0, running: 0, completed: 1, pass_rate: 1, fail_rate: 0,
  };
  const report = (dataRestore: any, id = 10) => ({
    task: { id, status: "COMPLETED", kind: "TEST_RUN" },
    summary: { cases: counts, steps: counts, conclusion: "PASS", final: true },
    ...(dataRestore === undefined ? {} : { data_restore: dataRestore }),
    cases: [],
  });
  mocks.all.mockResolvedValue([]);

  mocks.api.mockResolvedValue(report({ status: "FAILED", error_code: "RELEASE_RESTORE_FAILED" }));
  const failed = mount(ResultsPanel, {
    props: { taskId: 10 },
    global: { plugins: [router, ElementPlus], stubs: { QualityPanel: true } },
  });
  await flushPromises();
  const heading = failed.get(".task-report h2");
  expect(heading.text()).toContain("通过");
  expect(heading.text()).toContain("PASS");
  expect(heading.text()).not.toContain("恢复失败");
  expect(failed.get('[aria-label="数据恢复"]').text()).toContain("恢复失败");
  failed.unmount();

  mocks.api.mockResolvedValue(report({ status: "NOT_RUN" }, 11));
  const notRun = mount(ResultsPanel, {
    props: { taskId: 11 },
    global: { plugins: [router, ElementPlus], stubs: { QualityPanel: true } },
  });
  await flushPromises();
  expect(notRun.get('[aria-label="数据恢复"]').text()).toContain("未执行恢复");
  notRun.unmount();

  for (const dataRestore of [null, undefined]) {
    mocks.api.mockResolvedValue(report(dataRestore, 12));
    const old = mount(ResultsPanel, {
      props: { taskId: 12 },
      global: { plugins: [router, ElementPlus], stubs: { QualityPanel: true } },
    });
    await flushPromises();
    expect(old.find('[aria-label="数据恢复"]').exists()).toBe(false);
    old.unmount();
  }
});
