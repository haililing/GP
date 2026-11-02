import { expect, test } from "vitest";
import { safeRedirect } from "./navigation";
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
