<script setup lang="ts">
/**
 * 连续业务板块进度与导航条组件（SectionBar.vue）。
 *
 * 职责概述：
 * 供步骤编排器（StepEditor）与任务结果详情面板（ResultsPanel）复用，按连续同名板块（section）展示一条长业务链路的阶段切分、每段起止步骤范围与通过/失败状态汇总，支持点击快速跳转对应段落。
 */
const props = defineProps<{
  sections: {
    name: string;
    steps: number;
    from: number;
    to: number;
    pass?: number;
    fail?: number;
    skipped?: number;
  }[];
  /** 当前高亮哪一段（编辑器里是正在编辑的那段） */
  active?: string | null;
  /** 可点跳转；结果页也允许点（滚到那一段） */
  compact?: boolean;
}>();

// 通过事件传递用户意图，便于父组件统一处理顺序和未保存状态。
const emit = defineEmits<{ (e: "pick", name: string): void }>();

function state(item: { fail?: number; pass?: number; steps: number }) {
  if (item.fail) return "fail";
  if (item.pass !== undefined && item.pass >= item.steps) return "pass";
  if (item.pass) return "partial";
  return "idle";
}
</script>

<template>
  <div class="section-bar" :class="{ compact: props.compact }">
    <button
      v-for="(item, index) in props.sections"
      :key="item.name + index"
      class="section-chip"
      :class="[state(item), { active: props.active === item.name }]"
      :title="`第 ${item.from}–${item.to} 步 · ${item.steps} 个操作`"
      @click="emit('pick', item.name)"
    >
      <span class="section-index">{{ index + 1 }}</span>
      <span class="section-name">{{ item.name }}</span>
      <span class="section-meta">
        <template v-if="item.pass !== undefined && item.pass !== null">
          {{ item.pass }}/{{ item.steps }}
        </template>
        <template v-else>{{ item.steps }}</template>
      </span>
    </button>
    <span v-if="!props.sections.length" class="muted">还没有板块</span>
  </div>
</template>

<style scoped>
.section-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin: 2px 0 12px;
}
.section-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  appearance: none;
  border: 1px solid #e4e0f0;
  background: #fff;
  border-radius: 999px;
  padding: 4px 12px 4px 6px;
  cursor: pointer;
  font-size: 12px;
  color: #5b5468;
  transition: border-color 0.15s, background 0.15s;
}
.section-chip:hover {
  border-color: var(--el-color-primary-light-5);
}
.section-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #f1eefc;
  color: var(--el-color-primary);
  font-size: 11px;
  font-weight: 600;
}
.section-name {
  max-width: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.section-meta {
  color: #a49cb0;
  font-variant-numeric: tabular-nums;
}
.section-chip.active {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-weight: 600;
}
.section-chip.pass {
  border-color: #bfe0d2;
  background: #f2faf6;
}
.section-chip.pass .section-index {
  background: #dff0e8;
  color: #3d8c70;
}
.section-chip.fail {
  border-color: #f0c4c4;
  background: #fdf3f3;
}
.section-chip.fail .section-index {
  background: #fbe0e0;
  color: #c45656;
}
.section-chip.partial {
  border-color: #f3ddb5;
  background: #fffaf1;
}
</style>
