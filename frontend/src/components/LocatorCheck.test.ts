import { expect, test, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import ElementPlus from "element-plus";
import LocatorCheck from "./LocatorCheck.vue";

const api = vi.hoisted(() => vi.fn());
vi.mock("../api", () => ({ api, errorMessage: () => "request failed" }));
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

test("diagnostic retries retain the creation key until acknowledged", async () => {
  api
    .mockRejectedValueOnce(new Error("response lost"))
    .mockResolvedValueOnce({ id: 17 });
  const wrapper = mount(LocatorCheck, {
    props: { element: { id: 2, name: "Target", enabled: true }, cases: [] },
    global: { plugins: [ElementPlus] },
  });
  expect(wrapper.text()).toContain("不继承登录");
  await wrapper.find("form").trigger("submit");
  await flushPromises();
  await wrapper.find("form").trigger("submit");
  await flushPromises();
  expect(api.mock.calls[0][1]).toBe("/elements/2/validate");
  expect(api.mock.calls[0][2]).toEqual({
    preparation_case_id: null,
    timeout_ms: 120000,
  });
  expect(api.mock.calls[0][3]["Idempotency-Key"]).toBe(
    api.mock.calls[1][3]["Idempotency-Key"],
  );
  expect(wrapper.emitted("submitted")).toEqual([[17]]);
  wrapper.unmount();
});
