import { afterEach, expect, test, vi } from "vitest";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import ElementPlus from "element-plus";
import AssetTable from "./AssetTable.vue";

const executed = { id: 1, name: "设备借用", enabled: true, step_count: 3 };
const unexecuted = { id: 2, name: "设备归还", enabled: false };

function mountCases(canWrite: boolean) {
  return mount(AssetTable, {
    attachTo: document.body,
    props: {
      kind: "case",
      canWrite,
      rows: [executed, unexecuted],
      latestCaseResults: { 1: { status: "FAIL", taskId: 23 } },
    },
    global: { plugins: [ElementPlus] },
  });
}

enableAutoUnmount(afterEach);

test("keeps a case's current enabled state separate from its recorded task result", async () => {
  const wrapper = mountCases(true);
  await flushPromises();

  const headers = wrapper.findAll("th").map((header) => header.text());
  expect(headers).toContain("最近执行");
  const [first, second] = wrapper.findAll("tbody tr");
  expect(first!.text()).toContain("启用");
  expect(first!.text()).toContain("失败");
  expect(second!.text()).toContain("停用");
  expect(second!.text()).toContain("尚无执行结果");

  await first!
    .get('button[aria-label="查看任务 #23 的执行结果"]')
    .trigger("click");
  expect(wrapper.emitted("open-result")).toEqual([[23]]);
});

test.each([
  ["复制用例", "copy"],
  ["历史版本", "versions"],
  ["编辑用例", "edit"],
  ["停用", "disable"],
])(
  "opens %s from the chosen row's keyboard-accessible action menu",
  async (label, event) => {
    const wrapper = mountCases(true);
    await flushPromises();
    const row = wrapper.get("tbody tr");
    await row
      .findAll("button")
      .find((button) => button.text() === "编排步骤")!
      .trigger("click");
    expect(wrapper.emitted("step")).toEqual([[executed]]);

    const trigger = row.get('button[aria-label="设备借用的更多操作"]');
    await trigger.trigger("keydown", { key: "Enter", code: "Enter" });
    await vi.waitFor(() =>
      expect(trigger.attributes("aria-expanded")).toBe("true"),
    );
    const menu = document.querySelector(
      `[role="menu"][aria-labelledby="${trigger.attributes("id")}"]`,
    )!;
    const item = Array.from(
      menu.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find((button) => button.textContent?.trim() === label);
    expect(item).toBeDefined();
    item!.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Enter",
        code: "Enter",
        bubbles: true,
      }),
    );
    expect(wrapper.emitted(event)).toEqual([[executed]]);
  },
);

test("read-only users keep steps and version history without write actions", async () => {
  const wrapper = mountCases(false);
  await flushPromises();
  const row = wrapper.get("tbody tr");
  await row
    .findAll("button")
    .find((button) => button.text() === "查看步骤")!
    .trigger("click");
  expect(wrapper.emitted("step")).toEqual([[executed]]);

  const trigger = row.get('button[aria-label="设备借用的更多操作"]');
  await trigger.trigger("click");
  await vi.waitFor(() =>
    expect(trigger.attributes("aria-expanded")).toBe("true"),
  );
  const menu = document.querySelector(
    `[role="menu"][aria-labelledby="${trigger.attributes("id")}"]`,
  )!;
  const items = Array.from(
    menu.querySelectorAll<HTMLElement>('[role="menuitem"]'),
  );
  expect(items.map((item) => item.textContent?.trim())).toEqual(["历史版本"]);
  items[0]!.click();
  expect(wrapper.emitted("versions")).toEqual([[executed]]);
});
