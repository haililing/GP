<script setup lang="ts">
// WorkspaceMaintenance.vue　管理员工作区维护对话框。
// 清空平台内容和登记隔离环境共用入口，操作前先核对对象与范围。

import { ref } from "vue";
import { ElMessage } from "element-plus";
import { api, errorMessage } from "../api";

const emit = defineEmits<{ updated: [] }>();
const visible = ref(false);
const busy = ref(false);
const counts = ref<Record<string, number>>({});
const hosts = ref<{ code: string; port: number }[]>([]);
const source = ref("");
const useCurrent = ref(false);
const target = ref("");
const password = ref("");
const confirmation = ref("");
const result = ref("");
const labels: Record<string, string> = {
  project: "项目", test_case: "用例", task: "任务", artifact: "证据", environment: "环境", snapshot: "快照",
};

async function open() {
  try {
    const data = await api("get", "/environments/maintenance");
    counts.value = data.counts;
    hosts.value = data.hosts;
    result.value = "";
    visible.value = true;
  } catch (error) {
    ElMessage.error(errorMessage(error));
  }
}

// 退出或切换操作时清理确认信息，避免上一次输入被带到下一次操作。
function clearFields() {
  useCurrent.value = false;
  password.value = confirmation.value = source.value = target.value = "";
}

// 按当前维护模式区分提交内容，特别注意快照来源和目标环境不能混淆。
async function submit(reset: boolean) {
  if (busy.value) return;
  busy.value = true;
  try {
    if (reset) {
      const data = await api("post", "/environments/reset-workspace", {
        password: password.value, confirmation: confirmation.value, counts: counts.value,
      });
      result.value = "已清空，平台备份位于 .local/backups/" + data.backup;
    } else {
      const data = await api("post", "/environments/register-copy", {
        source: useCurrent.value ? target.value : source.value, target: target.value, use_current: useCurrent.value,
      });
      result.value = "已登记执行环境，基线 " + data.snapshot;
    }
    clearFields();
    emit("updated");
    counts.value = (await api("get", "/environments/maintenance")).counts;
  } catch (error) {
    ElMessage.error(errorMessage(error));
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <el-button @click="open">环境与资产维护</el-button>
  <el-dialog v-model="visible" title="环境与资产维护" width="660px" append-to-body
    :close-on-click-modal="false" :show-close="!busy" :close-on-press-escape="!busy" @closed="clearFields">
    <div v-loading="busy">
      <el-alert v-if="result" :title="result" type="success" :closable="false" />
      <h3>登记隔离执行环境</h3>
      <p>任务执行前后均会按基线恢复数据与附件。env_a 仅可用作来源。</p>
      <el-checkbox v-model="useCurrent" @change="target = ''">保留执行环境的现有数据作为独立基线</el-checkbox>
      <el-form label-width="100px">
        <el-form-item v-if="!useCurrent" label="基线来源">
          <el-select v-model="source" placeholder="选择来源">
            <el-option v-for="host in hosts" :key="host.code" :label="host.code + ' · ' + host.port" :value="host.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="执行环境">
          <el-select v-model="target" placeholder="选择执行环境">
            <el-option v-for="host in hosts" :key="host.code" :disabled="host.code === 'env_a' || (!useCurrent && host.code === source)"
              :label="host.code + ' · ' + host.port" :value="host.code" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :disabled="!target || (!useCurrent && (!source || target === source))" @click="submit(false)">保存基线并登记</el-button>
        </el-form-item>
      </el-form>
      <el-divider />
      <h3>清空全部测试资产</h3>
      <p>{{ Object.entries(counts).map(([key, n]) => labels[key] + " " + n).join("　") }}</p>
      <p>先备份平台库，再删除全部项目、项目凭据、需求、用例、任务、结果、缺陷及环境和快照登记。账号、系统配置、审计日志及归档所需的原文件保留。恢复需要离线还原备份。</p>
      <el-form label-width="100px">
        <el-form-item label="管理员密码"><el-input v-model="password" type="password" autocomplete="off" /></el-form-item>
        <el-form-item label="确认清空"><el-input v-model="confirmation" placeholder="输入清空测试资产" /></el-form-item>
        <el-form-item>
          <el-button type="danger" :disabled="!password || confirmation !== '清空测试资产'" @click="submit(true)">备份并清空</el-button>
        </el-form-item>
      </el-form>
    </div>
  </el-dialog>
</template>
