import { defineStore } from "pinia";
import { api, csrf, restore, setToken } from "./api";

export const useSession = defineStore("session", {
  state: () => ({ user: null as any, ready: false }),
  actions: {
    async initialize() {
      if (this.ready) return;
      try {
        this.user = (await restore(false)).user;
      } catch {
        this.user = null;
      }
      this.ready = true;
    },
    async login(username: string, password: string) {
      const result = await api("post", "/auth/login", { username, password });
      setToken(result.access_token);
      this.user = result.user;
      this.ready = true;
    },
    async logout() {
      try {
        await api("post", "/auth/logout", {}, { "X-CSRF-TOKEN": csrf() });
      } finally {
        this.user = null;
        setToken("");
      }
    },
  },
});
