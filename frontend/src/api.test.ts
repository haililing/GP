import { beforeEach, expect, test, vi } from "vitest";
import { AxiosError, AxiosHeaders } from "axios";

beforeEach(() => {
  vi.resetModules();
  document.cookie = "csrf_refresh_token=verification-csrf; path=/";
});

test("concurrent unauthorized requests share one refresh and retry only once", async () => {
  const { http, setToken } = await import("./api");
  let refreshes = 0;
  setToken("old");
  http.defaults.adapter = async (config: any) => {
    const response: any = {
      status: 200,
      statusText: "OK",
      headers: {},
      config,
      data: { code: "OK", data: { ok: true } },
    };
    if (config.url === "/auth/refresh") {
      refreshes++;
      expect(config.headers["X-CSRF-TOKEN"]).toBe("verification-csrf");
      await new Promise((resolve) => setTimeout(resolve, 15));
      response.data.data = {
        access_token: "renewed",
        user: { role: "tester" },
      };
      return response;
    }
    if (config.headers.Authorization === "Bearer old")
      throw new AxiosError(
        "unauthorized",
        "ERR_BAD_REQUEST",
        config,
        undefined,
        { ...response, status: 401 },
      );
    expect(config.headers.Authorization).toBe("Bearer renewed");
    return response;
  };
  const results = await Promise.all([
    http.get("/projects"),
    http.get("/keywords"),
  ]);
  expect(refreshes).toBe(1);
  expect(results.every((r) => r.status === 200)).toBe(true);
  expect(localStorage.length).toBe(0);
});

test("failed refresh clears memory and reports expiration without a retry loop", async () => {
  const { http, setToken, setExpiredHandler } = await import("./api");
  setToken("expired");
  const expired = vi.fn();
  setExpiredHandler(expired);
  let requests = 0;
  http.defaults.adapter = async (config: any) => {
    requests++;
    throw new AxiosError("unauthorized", "ERR_BAD_REQUEST", config, undefined, {
      status: 401,
      statusText: "Unauthorized",
      headers: new AxiosHeaders(),
      config,
      data: {},
    });
  };
  await expect(http.get("/projects")).rejects.toThrow();
  expect(requests).toBe(2);
  expect(expired).toHaveBeenCalledOnce();
});

test("initial anonymous session discovery leaves redirect handling to the route guard", async () => {
  const { http, restore, setExpiredHandler } = await import("./api");
  const expired = vi.fn();
  setExpiredHandler(expired);
  http.defaults.adapter = async () => {
    throw new Error("no initial session");
  };
  await expect(restore(false)).rejects.toThrow();
  expect(expired).not.toHaveBeenCalled();
});
