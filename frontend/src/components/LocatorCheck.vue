<script setup lang="ts">
// LocatorCheck.vue　元素定位诊断入口。
// 用户指定准备流程后提交检查任务，观察目标能否被唯一找到。

import { ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { api, errorMessage } from "../api";
const props = defineProps<{ element: any; cases: any[] }>();
const emit = defineEmits<{ submitted: [taskId: number] }>();
// 某些元素只有登录或打开弹窗后才会出现，需要先准备正确的页面状态。
const preparation = ref<number | null>(null),
  timeout = ref(120000),
  busy = ref(false);
let key = "";
watch(
  () => [props.element.id, preparation.value, timeout.value],
  () => {
    key = "";
  },
);
// 界面元素 · 提交定位诊断
// 提交后由后台执行诊断，页面拿到的是任务身份，后续结果到任务详情中查看。
async function submit() {
  busy.value = true;
  if (!key) key = crypto.randomUUID();
  try {
    const task = await api(
      "post",
      `/elements/${props.element.id}/validate`,
      { preparation_case_id: preparation.value, timeout_ms: timeout.value },
      { "Idempotency-Key": key },
    );
    key = "";
    emit("submitted", task.id);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <el-form label-position="top" @submit.prevent="submit">
    <p>
      <strong>{{ element.name }}</strong> · {{ element.locator_type }}：{{
        element.locator_value
      }}
    </p>
    <el-form-item label="准备用例（可选）"
      ><el-select
        v-model="preparation"
        clearable
        filterable
        placeholder="无准备：只打开目标页面路径"
        @clear="preparation = null"
        ><el-option
          v-for="item in cases.filter((c) => c.enabled)"
          :key="item.id"
          :value="item.id"
          :label="item.name" /></el-select
    ></el-form-item>
    <el-alert
      :closable="false"
      type="info"
      :title="
        preparation
          ? `将执行“${cases.find((c) => c.id === preparation)?.name}”的全部启用步骤。准备步骤可能修改业务数据，请确认在已授权范围内。`
          : '独立浏览器上下文，不继承登录。需要登录或打开弹窗的目标请选择准备用例。'
      "
    />
    <el-form-item label="总诊断时间预算（毫秒，含准备步骤）"
      ><el-input-number
        v-model="timeout"
        :min="1000"
        :max="120000"
        :step="1000"
    /></el-form-item>
    <p class="muted">
      由 Worker 按顺序执行准备步骤，然后仅观察目标匹配数量与可见性。
    </p>
    <el-button
      type="primary"
      :loading="busy"
      :disabled="!element.enabled"
      native-type="submit"
      >提交定位诊断</el-button
    >
  </el-form>
</template>
