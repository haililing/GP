import { expect, test, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createRouter, createMemoryHistory } from "vue-router";
import ElementPlus, { ElMessageBox } from "element-plus";
import TaskHistory from "./TaskHistory.vue";
const mocks = vi.hoisted(() => ({ api: vi.fn(), all: vi.fn() }));
vi.mock("../api", () => ({ ...mocks, errorMessage: () => "request failed" }));
vi.mock("../session", () => ({
  useSession: () => ({ user: { role: "admin" } }),
}));
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

test("history filters reach API, running progress and cancel reason are shown, polling ends on unmount", async () => {
  vi.useFakeTimers();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/", component: { template: "<div/>" } }],
  });
  await router.push("/");
  mocks.all.mockResolvedValue([]);
  mocks.api.mockImplementation(async (method: string) =>
    method === "get"
      ? {
          items: [
            {
              id: 31,
              project_id: 2,
              status: "RUNNING",
              created_at: "2026-11-02T00:00:00Z",
              progress: {
                cases_completed: 0,
                cases_total: 1,
                steps_completed: 1,
                steps_total: 4,
                current_case: { name: "Dedicated preparation" },
                current_step: { step_no: 2, keyword_code: "WAIT" },
                cancel_pending: false,
              },
            },
          ],
          total: 1,
        }
      : {},
  );
  const wrapper = mount(TaskHistory, {
    props: { projectId: 2 },
    global: { plugins: [router, ElementPlus], stubs: { ResultsPanel: true } },
  });
  await flushPromises();
  expect(wrapper.text()).toContain("Dedicated preparation");
  expect(wrapper.text()).toContain("第2步 WAIT");
  await wrapper.find('input[placeholder="任务ID"]').setValue("31");
  await wrapper
    .findAll("button")
    .find((b) => b.text() === "查询任务")!
    .trigger("click");
  await flushPromises();
  expect(
    mocks.api.mock.calls.some(
      ([, path]) =>
        path.includes("task_id=31") && path.includes("project_id=2"),
    ),
  ).toBe(true);
  const prompt = vi
    .spyOn(ElMessageBox, "prompt")
    .mockResolvedValue({
      value: "stop dedicated run",
      action: "confirm",
    } as unknown as Awaited<ReturnType<typeof ElMessageBox.prompt>>);
  await wrapper
    .findAll("button")
    .find((b) => b.text() === "取消任务")!
    .trigger("click");
  await flushPromises();
  expect(mocks.api).toHaveBeenCalledWith("post", "/tasks/31/cancel", {
    reason: "stop dedicated run",
  });
  wrapper.unmount();
  const count = mocks.api.mock.calls.length;
  await vi.advanceTimersByTimeAsync(6500);
  expect(mocks.api.mock.calls.length).toBe(count);
  prompt.mockRestore();
  vi.useRealTimers();
});

test("monitor presets filter server-side and open the canonical detail route with project context", async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/monitor", component: { template: "<div/>" } },
      { name: "task-detail", path: "/tasks/:taskId", component: { template: "<div/>" } },
    ],
  });
  await router.push("/monitor");
  mocks.all.mockResolvedValue([]);
  mocks.api.mockResolvedValue({
    items: [{
      id: 42,
      project_id: 17,
      status: "QUEUED",
      created_at: "2026-11-02T00:00:00Z",
      progress: { cases_completed: 0, cases_total: 1, steps_completed: 0, steps_total: 4 },
    }],
    total: 1,
  });
  const wrapper = mount(TaskHistory, {
    props: { source: "monitor", preset: "active" },
    global: { plugins: [router, ElementPlus] },
  });
  await flushPromises();
  expect(mocks.api).toHaveBeenLastCalledWith("get", "/tasks?page=1&active=true");

  await wrapper.setProps({ preset: "attention" });
  await flushPromises();
  expect(mocks.api).toHaveBeenLastCalledWith("get", "/tasks?page=1&exceptional=true");

  await wrapper.setProps({ preset: "all" });
  await flushPromises();
  expect(mocks.api).toHaveBeenLastCalledWith("get", "/tasks?page=1");

  await wrapper.findAll("button").find((button) => button.text() === "任务详情")?.trigger("click");
  await flushPromises();
  expect(router.currentRoute.value.fullPath).toBe("/tasks/42?from=monitor&project=17");
  wrapper.unmount();
});
