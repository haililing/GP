import { expect, test, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import ElementPlus from "element-plus";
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
  const second = wrapper.findAll(".step-row")[1];
  await second
    .findAll("button")
    .find((b) => b.text() === "上移")!
    .trigger("click");
  expect(wrapper.findAll(".step-row")[0].text()).toContain("WAIT");
  await wrapper
    .findAll(".step-row")[1]
    .findAll("button")
    .find((b) => b.text() === "删除")!
    .trigger("click");
  await wrapper
    .findAll("button")
    .find((b) => b.text() === "校验并保存步骤")!
    .trigger("click");
  await flushPromises();
  const generated = api.mock.calls.find(
    ([method, path]) => method === "post" && path.startsWith("/steps/generate"),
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
