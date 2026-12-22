import { expect, test, vi } from "vitest";
import { mount } from "@vue/test-utils";
import ElementPlus from "element-plus";
import QualityPanel from "./QualityPanel.vue";

/**
 * 「状态 / 次数 / 缺陷」三列属于治理视角，默认整列不渲染，
 * 只留维度、规则、严重级、现象与明细；打开高级视图才出现。
 * 之前只藏了导航里的缺陷 tab，结果面板里这三列一直露着，等于没藏。
 */
const mocks = vi.hoisted(() => ({ api: vi.fn(), all: vi.fn() }));
vi.mock("../api", () => ({ ...mocks, errorMessage: () => "request failed" }));

const findings = [
  {
    id: 1,
    dimension: "LAYOUT",
    rule_id: "layout.overflow_x",
    severity: "MAJOR",
    status: "NEW",
    title: "device 在 1440x900 下横向溢出（内容宽 1440 > 视口 1440）",
    occurrences: 1,
    defect_id: null,
    detail: { samples: [{ rect: [-40, 0, 60, 48] }] },
  },
];

function mountPanel(showAdvanced?: boolean) {
  mocks.api.mockResolvedValue({ items: findings, total: 1 });
  mocks.all.mockResolvedValue(findings);
  return mount(QualityPanel, {
    props: {
      taskId: 1,
      functional: "PASS",
      quality: { status: "FAIL", counts: { total: 1, new_by_severity: { MAJOR: 1 } } },
      ...(showAdvanced === undefined ? {} : { showAdvanced }),
    },
    global: { plugins: [ElementPlus] },
  });
}

async function settle() {
  await new Promise((r) => setTimeout(r, 0));
}

test("默认不渲染状态、次数、缺陷三列，也不出现提缺陷", async () => {
  const wrapper = mountPanel();
  await settle();
  const headers = wrapper.findAll("th").map((th) => th.text());
  expect(headers).toContain("维度");
  expect(headers).toContain("现象");
  expect(headers).not.toContain("状态");
  expect(headers).not.toContain("次数");
  expect(headers).not.toContain("缺陷");
  expect(wrapper.text()).not.toContain("提缺陷");
});

test("普通视图显示任务结束时的质量依据，区分元素越界与文档宽度", async () => {
  const wrapper = mountPanel();
  await wrapper.setProps({
    quality: {
      status: "FAIL",
      counts: { new: 0 },
      summary: { counts: { total: 1, new: 1 }, reasons: ["新增 1 个 MAJOR，门禁允许 0"] },
    },
  });
  await settle();
  expect(wrapper.text()).toContain("新增 1（严重");
  expect(wrapper.text()).toContain("新增 1 个 MAJOR，门禁允许 0");
  expect(wrapper.text()).toContain("有元素横向超出视口边界");
  expect(wrapper.text()).not.toContain("1440 > 视口 1440");
});

test("显式传 false 同样不渲染这三列", async () => {
  const wrapper = mountPanel(false);
  await settle();
  const headers = wrapper.findAll("th").map((th) => th.text());
  expect(headers).not.toContain("状态");
  expect(headers).not.toContain("缺陷");
});

test("高级视图下三列与提缺陷一起出现", async () => {
  const wrapper = mountPanel(true);
  await settle();
  const headers = wrapper.findAll("th").map((th) => th.text());
  expect(headers).toContain("状态");
  expect(headers).toContain("次数");
  expect(headers).toContain("缺陷");
  expect(wrapper.text()).toContain("提缺陷");
});
