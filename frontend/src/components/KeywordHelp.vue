<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { all, errorMessage } from "../api";
defineProps<{ code?: string }>();
const keywords = ref<any[]>([]);
onMounted(async () => {
  try {
    keywords.value = await all("/keywords");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
});
</script>
<template>
  <p class="muted">
    前置状态 → 关键字动作 → 后置状态共用步骤总预算。变量只支持
    TASK_ID、RUN_ID、CASE_RUN_ID；$${NAME} 表示字面量，无表达式执行。
  </p>
  <article
    v-for="row in keywords.filter((k) => !code || k.code === code)"
    :key="row.code"
    class="keyword-card"
  >
    <h2>
      {{ row.code }}
      <el-tag size="small"
        >{{ row.enabled ? "启用" : "停用" }} · v{{ row.version }}</el-tag
      >
    </h2>
    <p>{{ row.description }}</p>
    <h3>参数规则</h3>
    <ul>
      <li v-for="(rule, i) in row.help.parameters" :key="i">{{ rule }}</li>
    </ul>
    <h3>适用元素</h3>
    <p>{{ row.help.elements }}</p>
    <h3>成功条件</h3>
    <p>{{ row.help.success }}</p>
    <h3>异常说明</h3>
    <ul>
      <li v-for="(error, i) in row.help.errors" :key="i">{{ error }}</li>
    </ul>
    <h3>参数示例</h3>
    <pre>{{ JSON.stringify(row.help.examples, null, 2) }}</pre>
    <el-collapse
      ><el-collapse-item title="完整参数 Schema（只读）">
        <pre>{{ JSON.stringify(row.schema, null, 2) }}</pre>
      </el-collapse-item></el-collapse
    >
  </article>
</template>
