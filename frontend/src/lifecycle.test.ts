import { beforeEach, expect, test, vi } from "vitest";
import { manageResource } from "./lifecycle";

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  confirm: vi.fn(),
  alert: vi.fn(),
  error: vi.fn(),
  success: vi.fn(),
}));
vi.mock("./api", () => ({ api: mocks.api, errorMessage: () => "请求失败" }));
vi.mock("element-plus", () => ({
  ElMessageBox: { confirm: mocks.confirm, alert: mocks.alert },
  ElMessage: { error: mocks.error, success: mocks.success },
}));

beforeEach(() => vi.resetAllMocks());

test("存在引用只显示原因，不发删除请求", async () => {
  mocks.api.mockResolvedValueOnce({
    name: "工单列表",
    blockers: [{ label: "用例步骤", count: 2, ids: [8, 9] }],
  });
  expect(await manageResource(1, "element", { id: 5 }, "purge")).toBe(false);
  expect(mocks.alert.mock.calls[0][0]).toContain("用例步骤 × 2");
  expect(mocks.api).toHaveBeenCalledTimes(1);
  expect(mocks.confirm).not.toHaveBeenCalled();
});
test("取消确认不会删除资源", async () => {
  mocks.api.mockResolvedValueOnce({
    name: "空项目",
    blockers: [],
    confirmation: "stamp",
  });
  mocks.confirm.mockRejectedValueOnce("cancel");
  expect(await manageResource(1, "project", { id: 1 }, "purge")).toBe(false);
  expect(mocks.api.mock.calls).toEqual([
    ["get", "/projects/1/lifecycle/project/1"],
  ]);
});
test("永久删除携带预检指纹，提示将删除的明细", async () => {
  mocks.api.mockResolvedValueOnce({
    name: "示例",
    blockers: [],
    confirmation: "stamp",
    included: "2 条数据行",
  });
  expect(await manageResource(1, "dataset", { id: 9 }, "purge")).toBe(true);
  expect(mocks.confirm.mock.calls[0][0]).toContain("2 条数据行");
  expect(mocks.api.mock.calls[1]).toEqual([
    "delete",
    "/projects/1/lifecycle/dataset/9",
    { confirmation: "stamp" },
  ]);
});
test("归档与永久删除请求分开", async () => {
  expect(
    await manageResource(1, "case", { id: 2, name: "练习" }, "archive"),
  ).toBe(true);
  expect(mocks.api.mock.calls).toEqual([
    ["patch", "/projects/1/lifecycle/case/2", { action: "archive" }],
  ]);
});
