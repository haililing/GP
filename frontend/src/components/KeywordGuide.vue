<script setup lang="ts">
// 关键字管理 · 展示单个操作的用法
// help 由父组件按当前操作传入，参数说明、示例和成功条件来自同一条目录记录。
defineProps<{
  help: {
    scenario: string;
    elements: string;
    parameters: string[];
    success: string;
    examples: Record<string, unknown>[];
  };
}>();
</script>

<template>
  <section class="keyword-guide">
    <p v-if="help.scenario" class="scenario">{{ help.scenario }}</p>
    <p><strong>元素怎么选</strong>　{{ help.elements }}</p>
    <strong>参数怎么填</strong>
    <ul>
      <li v-for="rule in help.parameters" :key="rule">{{ rule }}</li>
    </ul>
    <p><strong>怎样算通过</strong>　{{ help.success }}</p>
    <details>
      <summary>查看参数示例（JSON，每段对应一个步骤）</summary>
      <pre v-for="(example, i) in help.examples" :key="i">{{
        JSON.stringify(example, null, 2)
      }}</pre>
    </details>
  </section>
</template>

<style scoped>
.keyword-guide {
  line-height: 1.75;
  overflow-wrap: anywhere;
  margin: 12px 0;
}
.scenario {
  border-left: 3px solid var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  padding: 8px 12px;
}
p,
ul {
  margin: 8px 0;
}
ul {
  padding-left: 1.4em;
}
li + li {
  margin-top: 6px;
}
summary {
  color: var(--el-color-primary);
  cursor: pointer;
}
pre {
  background: var(--el-fill-color-light);
  padding: 10px;
  border-radius: 6px;
}
</style>
