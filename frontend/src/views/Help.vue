<script setup lang="ts">
// Help.vue　测试人员的关键字帮助页面。
// 这里负责页面标题和布局，目录读取与参数展示见 KeywordHelp.vue。

// 复用帮助组件，便于与工作台其他入口使用同一套说明。
import KeywordHelp from "../components/KeywordHelp.vue";
</script>
<template>
  <div class="page-heading">
    <div>
      <span class="eyebrow">KEYWORD GUIDE</span>
      <h1>关键字帮助<span class="title-dot">.</span></h1>
      <p>参数、适用元素与真实结果的判断规则。</p>
    </div>
  </div>
  <section class="panel"><KeywordHelp /></section>
</template>
