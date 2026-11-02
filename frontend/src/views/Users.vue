<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, errorMessage } from "../api";
import { useSession } from "../session";
import { useRouter } from "vue-router";
const router = useRouter();
const session = useSession();
const rows = ref<any[]>([]),
  total = ref(0),
  page = ref(1),
  username = ref("");
const dialog = ref(false),
  mode = ref("create"),
  selected = ref<any>(null),
  busy = ref(false);
const form = ref<any>({
  username: "",
  password: "",
  role: "tester",
  enabled: true,
});
async function load() {
  try {
    const data = await api(
      "get",
      `/users?${new URLSearchParams({ page: String(page.value), username: username.value })}`,
    );
    rows.value = data.items;
    total.value = data.total;
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
onMounted(load);
function open(action: string, row?: any) {
  mode.value = action;
  selected.value = row;
  form.value = {
    username: row?.username || "",
    password: "",
    role: row?.role || "tester",
    enabled: row?.enabled ?? true,
  };
  dialog.value = true;
}
async function save() {
  busy.value = true;
  try {
    const data =
      mode.value === "reset"
        ? { password: form.value.password }
        : {
            username: form.value.username,
            role: form.value.role,
            enabled: form.value.enabled,
            ...(mode.value === "create"
              ? { password: form.value.password }
              : {}),
          };
    await api(
      mode.value === "edit" ? "patch" : "post",
      mode.value === "create"
        ? "/users"
        : `/users/${selected.value.id}${mode.value === "reset" ? "/reset-password" : ""}`,
      data,
    );
    dialog.value = false;
    form.value.password = "";
    ElMessage.success("用户配置已保存");
    if (selected.value?.id === session.user?.id) {
      try {
        await session.logout();
      } catch {
        /* A changed identity has already revoked this session. */
      }
      await router.replace("/login");
      return;
    }
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
async function toggle(row: any) {
  try {
    await ElMessageBox.confirm(
      `${row.enabled ? "停用" : "启用"}平台用户“${row.username}”？状态变化会撤销该用户会话。`,
      "用户状态",
    );
    await api("patch", `/users/${row.id}`, {
      username: row.username,
      role: row.role,
      enabled: !row.enabled,
    });
    await load();
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(errorMessage(e));
  }
}
</script>
<template>
  <div class="page-heading">
    <div>
      <span class="eyebrow">PLATFORM USERS</span>
      <h1>用户管理<span class="title-dot">.</span></h1>
      <p>维护平台账号。停用、修改身份或重置密码后撤销已有会话。</p>
    </div>
    <el-button type="primary" @click="open('create')">新增用户</el-button>
  </div>
  <section class="panel">
    <div class="section-toolbar">
      <el-input
        v-model="username"
        placeholder="搜索用户名"
        clearable
        style="max-width: 320px"
        @keyup.enter="
          page = 1;
          load();
        "
      /><el-button
        @click="
          page = 1;
          load();
        "
        >查询</el-button
      >
    </div>
    <el-table :data="rows"
      ><el-table-column prop="id" label="ID" width="80" /><el-table-column
        prop="username"
        label="用户名"
      /><el-table-column label="角色"
        ><template #default="{ row }">{{
          row.role === "admin" ? "管理员" : "测试人员"
        }}</template></el-table-column
      ><el-table-column label="状态"
        ><template #default="{ row }">{{
          row.enabled ? "启用" : "停用"
        }}</template></el-table-column
      ><el-table-column label="操作" width="300"
        ><template #default="{ row }"
          ><el-button text @click="open('edit', row)">编辑</el-button
          ><el-button
            text
            @click="toggle(row)"
            :disabled="row.id === session.user?.id"
            >{{ row.enabled ? "停用" : "启用" }}</el-button
          ><el-button text type="danger" @click="open('reset', row)"
            >重置密码</el-button
          ></template
        ></el-table-column
      ></el-table
    >
    <el-pagination
      v-model:current-page="page"
      :page-size="20"
      :total="total"
      layout="prev,pager,next,total"
      @current-change="load"
    />
  </section>
  <el-dialog
    v-model="dialog"
    :title="
      mode === 'create'
        ? '新增用户'
        : mode === 'reset'
          ? '重置密码'
          : '编辑用户'
    "
    width="480px"
    @closed="form.password = ''"
  >
    <el-form label-position="top" @submit.prevent="save"
      ><template v-if="mode !== 'reset'"
        ><el-form-item label="用户名"
          ><el-input v-model="form.username" maxlength="80" /></el-form-item
        ><el-form-item label="角色"
          ><el-select v-model="form.role"
            ><el-option label="测试人员" value="tester" /><el-option
              label="管理员"
              value="admin" /></el-select></el-form-item
        ><el-form-item label="启用"
          ><el-switch v-model="form.enabled" /></el-form-item></template
      ><el-form-item v-if="mode !== 'edit'" label="新密码（12–256字符）"
        ><el-input
          v-model="form.password"
          type="password"
          autocomplete="new-password"
          maxlength="256"
      /></el-form-item>
      <p v-if="mode === 'reset'" class="muted">
        重置后需使用新密码重新登录，旧登录会话立即失效。
      </p>
      <el-button type="primary" native-type="submit" :loading="busy"
        >保存用户</el-button
      ></el-form
    >
  </el-dialog>
</template>
