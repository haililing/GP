import axios from "axios";

export const http = axios.create({ baseURL: "/api/v1", withCredentials: true });
let accessToken = "";
let refreshFlight: Promise<any> | null = null;
let onExpired = () => {};

export function setToken(token: string) {
  accessToken = token;
}
export function setExpiredHandler(fn: () => void) {
  onExpired = fn;
}
export function csrf() {
  return decodeURIComponent(
    document.cookie
      .split("; ")
      .find((item) => item.startsWith("csrf_refresh_token="))
      ?.split("=")[1] || "",
  );
}
export async function restore(notifyExpiration = true) {
  if (!refreshFlight) {
    refreshFlight = http
      .post("/auth/refresh", {}, { headers: { "X-CSRF-TOKEN": csrf() } })
      .then(({ data }) => {
        setToken(data.data.access_token);
        return data.data;
      })
      .catch((error) => {
        setToken("");
        if (notifyExpiration) onExpired();
        throw error;
      })
      .finally(() => {
        refreshFlight = null;
      });
  }
  return refreshFlight;
}
http.interceptors.request.use((config) => {
  if (accessToken && !config.url?.startsWith("/auth/"))
    config.headers.Authorization = `Bearer ${accessToken}`;
  return config;
});
http.interceptors.response.use(
  (res) => res,
  async (error) => {
    const config = error.config;
    if (
      error.response?.status === 401 &&
      config &&
      !config._retried &&
      !config.url?.startsWith("/auth/")
    ) {
      config._retried = true;
      await restore();
      return http.request(config);
    }
    throw error;
  },
);
export async function api(
  method: string,
  path: string,
  data?: any,
  headers?: Record<string, string>,
) {
  const res = await http.request({ method, url: path, data, headers });
  return res.data.data;
}
export async function all(path: string) {
  const rows: any[] = [];
  let page = 1;
  for (;;) {
    const result = await api(
      "get",
      path + (path.includes("?") ? "&" : "?") + `page=${page}&page_size=100`,
    );
    rows.push(...result.items);
    if (rows.length >= result.total) return rows;
    page++;
  }
}
export function errorMessage(error: any) {
  const data = error.response?.data;
  return data
    ? `${data.message}${
        data.data?.fields
          ? "：" +
            Object.entries(data.data.fields)
              .map(([key, value]) => `${key} (${value})`)
              .join("，")
          : ""
      } · 请求 ${data.request_id}`
    : "无法连接平台，请检查本机服务。";
}
