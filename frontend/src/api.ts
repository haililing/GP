/**
 * 前端 HTTP 请求统一封装与双令牌无感续期模块（api.ts）。
 *
 * 职责概述：
 * 1. 基于 Axios 封装 /api/v1 公共请求客户端，内存中维护短期 accessToken 并通过请求拦截器自动注入 Bearer 认证头。
 * 2. 在响应拦截器中捕获 401 过期状态，利用共享 Promise（refreshFlight）并发合并调用 /auth/refresh 换取新令牌并自动重放原请求。
 * 3. 提供统一业务数据剥壳（api）、二进制文件流下载（download）、自动循环翻页拉取全量资源（all）与可读错误信息拼接（errorMessage）。
 */

import axios from "axios";

export const http = axios.create({ baseURL: "/api/v1", withCredentials: true });

// ── 登录状态与请求重试 ──
let accessToken = "";

// refreshFlight 保存正在进行的续期操作。
// Promise 可以让多个等待者共享同一个结果，空值表示没有人在续期。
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
// 多个页面请求可能同时发现登录过期。共用正在进行的刷新请求，避免反复续期。
export async function restore(notifyExpiration = true) {
  // 第一个调用者负责发请求，后来的调用者直接等待同一份结果。如果续期失败，
  // 调用方会知道原请求无法继续。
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
// 统一为业务请求附加访问令牌，调用方只需提供接口路径和业务参数。
http.interceptors.request.use((config) => {
  if (accessToken && !config.url?.startsWith("/auth/"))
    config.headers.Authorization = `Bearer ${accessToken}`;
  return config;
});
// 响应失败时区分会话过期和普通业务错误，避免把所有失败都当成退出登录。
http.interceptors.response.use(
  (res) => res,
  async (error) => {
    const config = error.config;

    // 401 表示当前请求没有可用的登录身份。认证请求本身不再触发续期，
    // 否则登录失败会陷入循环。
    if (
      error.response?.status === 401 &&
      config &&
      !config._retried &&
      !config.url?.startsWith("/auth/")
    ) {
      // 先标记原请求已经重试过，再等待身份恢复。如果重发后仍是 401，就把错误交回页面。
      config._retried = true;
      await restore();
      return http.request(config);
    }
    throw error;
  },
);

// ── 组件与后端之间的数据格式 ──
// 普通业务请求从这里取得后端返回的数据。文件下载要用下面单独的二进制处理流程。
export async function api(
  method: string,
  path: string,
  data?: any,
  headers?: Record<string, string>,
) {
  const res = await http.request({ method, url: path, data, headers });

  // 外层 data 是 Axios 收到的响应体，
  // 内层 data 才是平台统一包装的业务结果。
  // 组件因此能直接使用 task.id 等字段。
  return res.data.data;
}

/** 二进制下载：走同一个 axios 实例，自动带上 Bearer 与刷新逻辑。 */
// 把服务端返回的二进制内容交给浏览器下载，文件名由调用页面提供。
export async function download(path: string, filename: string) {
  const res = await http.request({ method: "get", url: path, responseType: "blob" });

  // 浏览器不能直接把二进制对象当作链接。先申请临时地址，再通过下载链接交给浏览器处理。
  const url = URL.createObjectURL(res.data as Blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
// 资源选择器有时需要完整列表，逐页取完才能避免只显示第一页的元素。
export async function all(path: string) {
  const rows: any[] = [];

  // rows 存已读取的项目，page 是下一次要请求的页码。
  // 页面上的资源下拉框需要完整列表。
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
