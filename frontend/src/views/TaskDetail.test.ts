import { flushPromises, mount } from "@vue/test-utils";
import ElementPlus from "element-plus";
import { expect, test, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import TaskDetail from "./TaskDetail.vue";

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  all: vi.fn(),
  session: { user: { id: 7, role: "tester" } },
}));
vi.mock("../api", () => ({ ...mocks, errorMessage: () => "request failed" }));
vi.mock("../session", () => ({ useSession: () => mocks.session }));

async function openDraft(path: string, projectRole: string, createdBy = 7) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/tasks/:taskId", component: TaskDetail },
      ...["/", "/projects", "/monitor"].map((path) => ({ path, component: { template: "<div/>" } })),
    ],
  });
  let status = "CREATED";
  const counts = { total: 0, pass: 0, fail: 0, skipped: 0, interrupted: 0, pending: 0, running: 0, completed: 0, pass_rate: null, fail_rate: null };
  mocks.all.mockResolvedValue([]);
  mocks.api.mockReset().mockImplementation(async (method: string, path: string) => {
    if (method === "get" && path === "/tasks/31/results") {
      return {
        task: { id: 31, project_id: 17, created_by: createdBy, status, kind: "TEST_RUN" },
        summary: { cases: counts, steps: counts, conclusion: "PENDING", final: false },
        cases: [],
      };
    }
    if (method === "get" && path === "/projects/17") return { id: 17, name: "设备验收", role: projectRole };
    if (method === "post" && path === "/tasks/31/submit") {
      status = "QUEUED";
      return { id: 31, status };
    }
    throw new Error(`Unexpected request ${method} ${path}`);
  });
  await router.push(path);
  const wrapper = mount(TaskDetail, { global: { plugins: [router, ElementPlus] } });
  await flushPromises();
  return wrapper;
}

test("tester can submit their draft and return to the actual project's task tab", async () => {
  mocks.session.user.role = "tester";
  const wrapper = await openDraft("/tasks/31?from=workspace&project=999", "editor");
  expect(wrapper.get("h1").text()).toBe("任务 #31");
  expect(wrapper.get('a').attributes("href")).toBe("/?project=17&tab=tasks");
  await wrapper.findAll("button").find((button) => button.text() === "提交执行")?.trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("排队中 / QUEUED");
  expect(wrapper.text()).not.toContain("提交执行");
  wrapper.unmount();
});

test.each([
  { role: "tester", projectRole: "viewer", creator: 7, path: "/tasks/31?from=workspace", back: "/?project=17&tab=tasks", cancel: false },
  { role: "tester", projectRole: "owner", creator: 8, path: "/tasks/31?from=workspace", back: "/?project=17&tab=tasks", cancel: false },
  { role: "admin", projectRole: "viewer", creator: 7, path: "/tasks/31", back: "/monitor", cancel: true },
  { role: "admin", projectRole: "viewer", creator: 7, path: "/tasks/31?from=workspace", back: "/projects?project=17&tab=tasks", cancel: true },
])("$role / $projectRole opening $path cannot submit this draft", async ({ role, projectRole, creator, path, back, cancel }) => {
  mocks.session.user.role = role;
  const wrapper = await openDraft(path, projectRole, creator);
  expect(wrapper.get('a').attributes("href")).toBe(back);
  expect(wrapper.text()).not.toContain("提交执行");
  expect(wrapper.findAll("button").some((button) => button.text() === "取消任务")).toBe(cancel);
  wrapper.unmount();
});
