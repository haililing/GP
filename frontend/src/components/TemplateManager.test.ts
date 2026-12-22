import { afterEach, expect, test, vi } from "vitest";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import ElementPlus from "element-plus";
import TemplateManager from "./TemplateManager.vue";

const api = vi.hoisted(() => vi.fn());
vi.mock("../api", () => ({
  api,
  all: async () => [],
  errorMessage: (error: Error) => error.message,
}));

enableAutoUnmount(afterEach);

test("creates an independent template with the selected case's step sessions and sections", async () => {
  const studentStep = {
    step_no: 1,
    keyword_code: "CLICK",
    session: "student",
    section: "提交申请",
    element_id: 17,
    params: {},
    precondition_state_id: 4,
    expected_state_id: 5,
    timeout_ms: 3000,
    enabled: true,
  };
  const reviewerStep = {
    step_no: 2,
    keyword_code: "OPEN",
    session: "reviewer",
    section: null,
    element_id: null,
    params: { path: "/review" },
    precondition_state_id: null,
    expected_state_id: null,
    timeout_ms: null,
    enabled: false,
  };
  const sourceSteps = [
    { id: 61, case_id: 42, ...studentStep },
    { id: 62, case_id: 42, ...reviewerStep },
  ];
  api.mockImplementation(async (method: string, path: string, data: object) => {
    if (method === "get" && path === "/test-cases/42/steps") {
      return { steps: sourceSteps };
    }
    if (method === "post" && path === "/step-templates") {
      return { id: 9, ...data };
    }
    throw new Error(`Unexpected request: ${method} ${path}`);
  });
  const wrapper = mount(TemplateManager, {
    attachTo: document.body,
    props: {
      projectId: 1,
      cases: [
        { id: 40, name: "设备归还" },
        { id: 42, name: "借用申请与审核" },
      ],
      elements: [],
      states: [],
      secrets: [],
    },
    global: { plugins: [ElementPlus], stubs: { StepEditor: true } },
  });
  await wrapper
    .findAll("button")
    .find((button) => button.text() === "从用例创建模板")!
    .trigger("click");
  const dialog = wrapper.get('[role="dialog"]');
  await dialog.get('input[maxlength="120"]').setValue("借用准备模板");
  await dialog.get(".el-select__wrapper").trigger("click");
  const option = Array.from(
    document.querySelectorAll<HTMLElement>('[role="option"]'),
  ).find((item) => item.textContent?.trim() === "借用申请与审核");
  expect(option).toBeDefined();
  option!.click();
  await dialog
    .findAll("button")
    .find((button) => button.text() === "创建独立模板")!
    .trigger("click");
  await flushPromises();

  expect(api).toHaveBeenNthCalledWith(1, "get", "/test-cases/42/steps");
  expect(api).toHaveBeenNthCalledWith(2, "post", "/step-templates", {
    project_id: 1,
    name: "借用准备模板",
    description: "",
    enabled: true,
    steps: [studentStep, reviewerStep],
  });
  expect(wrapper.get("h3").text()).toContain("借用准备模板");
});
