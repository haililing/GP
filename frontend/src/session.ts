// session.ts　登录状态仓库。
// 各页面通过同一份 Pinia 状态读取当前用户，登录和退出同时维护请求凭据。

import { defineStore } from "pinia";
import { api, csrf, restore, setToken } from "./api";

export const useSession = defineStore("session", {
  state: () => ({ user: null as any, ready: false }),
  actions: {
    // 第一次进站时用户可能已经登录过。ready 只表示检查过会话，
    // 是否登录还要看 user。
    // 刷新网页会丢失内存状态，先尝试恢复已有会话，再让路由决定去向。
    async initialize() {
      if (this.ready) return;
      try {
        this.user = (await restore(false)).user;
      } catch {
        this.user = null;
      }
      this.ready = true;
    },
    // 平台登录只建立工作台身份。被测系统的账号由项目配置另行绑定。
    async login(username: string, password: string) {
      // 平台登录建立工作台会话。被测网站登录由执行引擎按项目角色处理。
      const result = await api("post", "/auth/login", { username, password });
      // access_token 放内存供后续请求携带；user 里的 role 决定菜单、首页和权限。
      setToken(result.access_token);
      this.user = result.user;
      this.ready = true;
    },
    // 退出时既要通知后端，也要处理浏览器当前保存的登录状态。
    async logout() {
      try {
        // 主动退出要结束服务端会话，否则刷新页面时可能再次恢复原身份。
        await api("post", "/auth/logout", {}, { "X-CSRF-TOKEN": csrf() });
      } finally {
        this.user = null;
        setToken("");
      }
    },
  },
});
