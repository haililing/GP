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
app.use(createPinia()).use(router).use(ElementPlus, { locale: zhCn });
setExpiredHandler(() => {
  const session = useSession();
  session.user = null;
  if (router.currentRoute.value.path !== "/login")
    void router.replace("/login");
});
app.mount("#app");
