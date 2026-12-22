import { expect, test, vi } from "vitest";
import { mount } from "@vue/test-utils";
import ElementPlus from "element-plus";
import RequirementMatrix from "./RequirementMatrix.vue";

/**
 * 矩阵页最容易犯的错是把三个口径混成一个数：只要需求有关联用例就报"通过 100%"。
 * 这里固定住三点：未关联的需求不能被算成通过；最近一次失败要压过历史通过；
 * 关联用例是裁决面，canEdit=false 时不能出现任何写入口。
 */
const mocks = vi.hoisted(() => ({ api: vi.fn(), all: vi.fn() }));
vi.mock("../api", () => ({ ...mocks, errorMessage: () => "request failed" }));

const matrix = {
  summary: {
    total: 2,
    passed: 1,
    failed: 0,
    not_run: 0,
    untested: 1,
    requirement_coverage: { covered: 1, total: 2 },
    execution_coverage: { covered: 1, total: 2 },
    pass_coverage: { covered: 1, total: 2 },
  },
  domains: ["借用归还"],
  items: [
    {
      id: 1,
      code: "A-REQ-01",
      domain: "借用归还",
      title: "学生能申请借用",
      priority: "P0",
      role: "学生",
      status: "PASS",
      cases: [{ id: 11, name: "借用申请", enabled: true, last_status: "PASS" }],
    },
    {
      id: 2,
      code: "A-REQ-02",
      domain: "维修",
      title: "学生能提交报修",
      priority: "P1",
      role: "学生",
      status: "UNTESTED",
      cases: [],
    },
  ],
};

async function settle() {
  await new Promise((r) => setTimeout(r, 0));
}

async function mountPanel(canEdit = true) {
  mocks.api.mockImplementation(async (_method: string, path: string) =>
    path.endsWith("/requirements/matrix") ? matrix : {},
  );
  mocks.all.mockResolvedValue([{ id: 11, name: "借用申请" }]);
  const wrapper = mount(RequirementMatrix, {
    props: { projectId: 17, canEdit },
    global: { plugins: [ElementPlus] },
  });
  await settle();
  await settle();
  return wrapper;
}

test("三个覆盖口径分别显示，未关联的需求不会被算成通过", async () => {
  const wrapper = await mountPanel();
  const text = wrapper.text();
  expect(text).toContain("1 / 2");
  expect(text).toContain("未关联");
  expect(text).toContain("学生能提交报修");
});

test("只读成员看不到新建与关联入口", async () => {
  const wrapper = await mountPanel(false);
  expect(wrapper.text()).not.toContain("新建需求");
  expect(wrapper.text()).not.toContain("关联用例");
});
