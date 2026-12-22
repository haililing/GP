// main.ts　前端启动入口。
// 创建 Vue 应用后注册状态管理、路由和中文组件库，最后挂载到页面。

import { createApp } from "vue";
import { createPinia } from "pinia";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import "element-plus/dist/index.css";
import "./style.css";
import App from "./App.vue";
import { router } from "./router";
import { setExpiredHandler } from "./api";
import { useSession } from "./session";

const app = createApp(App);
// Pinia 提供共享登录状态，路由负责页面切换，Element Plus 提供表单和表格控件。
app.use(createPinia()).use(router).use(ElementPlus, { locale: zhCn });
setExpiredHandler(() => {
  const session = useSession();
  // 会话失效后先清除内存中的用户身份，再决定是否跳转登录页。
  session.user = null;
  if (router.currentRoute.value.path !== "/login")
    void router.replace("/login");
});
app.mount("#app");
