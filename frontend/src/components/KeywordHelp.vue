<script setup lang="ts">
// KeywordHelp.vue　关键字帮助。
// 测试人员在这里查看操作说明、参数限制和示例，实际操作函数见 Engine.EXECUTORS。

import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { errorMessage } from "../api";
import { keywordDirectory } from "../keywordDirectory";
import KeywordGuide from "./KeywordGuide.vue";
defineProps<{ code?: string }>();
const keywords = ref<any[]>([]);
// 关键字管理 · 显示参数限制和示例
// 直接展示目录中的启停状态、使用示例和参数限制，确保帮助随配置变化。
onMounted(async () => {
  try {
    keywords.value = await keywordDirectory();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
});
</script>
<template>
  <p class="muted">
    检查前置状态、执行动作和检查后置状态共用同一个步骤的超时时间。
    支持变量的字段可以引用内置编号（如 ${CASE_RUN_ID}）或前面步骤已保存的变量。
    要原样输入 ${NAME}，请写 $${NAME}。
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
    <p v-if="row.policy">
      分类 {{ row.policy.category }}
      <span v-if="row.policy.excluded.length">
        · 禁用 {{ row.choice_field }} 选项
        {{ row.policy.excluded.join("、") }}</span
      >
      <span v-if="row.policy.max_literal_length">
        · 文本参数最多 {{ row.policy.max_literal_length }} 字符</span
      >
      <span v-if="row.policy.max_timeout_ms">
        · 自定义超时最多 {{ row.policy.max_timeout_ms }} 毫秒</span
      >
    </p>
    <KeywordGuide :help="row.help" />
    <h3>异常说明</h3>
    <ul>
      <li v-for="(error, i) in row.help.errors" :key="i">{{ error }}</li>
    </ul>
    <el-collapse
      ><el-collapse-item title="完整参数 Schema（只读）">
        <pre>{{ JSON.stringify(row.schema, null, 2) }}</pre>
      </el-collapse-item></el-collapse
    >
  </article>
</template>
