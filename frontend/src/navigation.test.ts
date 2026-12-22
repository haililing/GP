import { expect, test } from "vitest";
import { legacyTaskLocation, safeRedirect } from "./navigation";
test("login restores known local admin and report destinations and rejects external or unknown paths", () => {
  expect(safeRedirect("/users")).toBe("/users");
  expect(safeRedirect("/monitor?task=9")).toBe("/monitor?task=9");
  expect(safeRedirect("/?task=9&case=4&step=12")).toBe(
    "/?task=9&case=4&step=12",
  );
  for (const value of [
    "//outside.example",
    "/\\outside.example",
    "https://outside.example",
    "/unknown",
    "/login",
    undefined,
  ])
    expect(safeRedirect(value)).toBe("/");
});

test("administrator opens monitoring by default and can follow a project link", () => {
  expect(safeRedirect(undefined, "admin")).toBe("/monitor");
  expect(safeRedirect("/", "admin")).toBe("/monitor");
  expect(safeRedirect("/projects", "admin")).toBe("/projects");
  expect(safeRedirect("/?task=9", "admin")).toBe("/?task=9");
  expect(safeRedirect("/monitor", "tester")).toBe("/");
});

test("restores canonical task detail and redirects legacy workbench or monitor links with evidence selection", () => {
  expect(safeRedirect("/tasks/285?case=4&step=12", "tester")).toBe(
    "/tasks/285?case=4&step=12",
  );
  expect(safeRedirect("/tasks/0", "tester")).toBe("/");
  expect(legacyTaskLocation("/projects", { task: "285", project: "17", case: "4", step: "12" })).toMatchObject({
    name: "task-detail",
    params: { taskId: 285 },
    query: { from: "workspace", project: "17", case: "4", step: "12" },
    replace: true,
  });
  expect(legacyTaskLocation("/monitor", { task: "187" })?.query.from).toBe("monitor");
  expect(legacyTaskLocation("/tasks/285", { task: "285" })).toBeUndefined();
  expect(legacyTaskLocation("/", { task: ["1", "2"] })).toBeUndefined();
});
