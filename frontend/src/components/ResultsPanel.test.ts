import { expect, test, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
import ElementPlus from "element-plus";
import ResultsPanel from "./ResultsPanel.vue";

const mocks = vi.hoisted(() => ({ api: vi.fn(), all: vi.fn(), get: vi.fn() }));
vi.mock("../api", () => ({
  ...mocks,
  http: { get: mocks.get },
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
    routes: [{ path: "/", component: { template: "<div />" } }],
  });
  await router.push("/?task=9&case=4&step=12");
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
            evidence: { postcondition: { passed: false } },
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
  expect(router.currentRoute.value.query.step).toBeUndefined();
  wrapper.unmount();
});
