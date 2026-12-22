<script setup lang="ts">
// AssetTable.vue　工作台资产列表。
// 根据资源种类展示页面、元素或用例，通过事件把用户操作交还给工作台。

import { ArrowDown } from "@element-plus/icons-vue";

/**
 * 资产表：页面 / 元素 / 页面状态 / 用例共用的一张表。
 *
 * 抽出来的理由不是"复用好看"，而是**它们要出现在两个地方**：
 * 用例在主舞台，页面/元素/状态在资源抽屉。同一份标记放两处，改一处忘一处，
 * 抽屉里的表和主舞台上的表就会慢慢长得不一样。
 *
 * 这个组件只负责"长什么样"，不碰数据与弹窗：增删改的动作一律 emit 回 Workspace，
 * 因为那些动作依赖它的状态（编辑表单、诊断面板、扫描对话框）。
 */
// 最近执行结果属于历史任务。编辑当前用例时不能据此推断新版本已经通过。
type LatestCaseResult = {
  status: string;
  taskId: number;
  finishedAt?: string | null;
};

const props = defineProps<{
  rows: any[];
  kind: "page" | "element" | "state" | "case";
  canWrite: boolean;
  canManage?: boolean;
  latestCaseResults?: Readonly<
    Record<number, LatestCaseResult | undefined>
  > | null;
}>();

// 资源表只发出操作事件，由工作台根据当前页签决定使用哪种表单与保存接口。
const emit = defineEmits<{
  (e: "create"): void;
  (e: "edit", row: any): void;
  (e: "disable", row: any): void;
  (e: "manage", row: any, action: string): void;
  (e: "copy", row: any): void;
  (e: "versions", row: any): void;
  (e: "step", row: any): void;
  (e: "open-result", taskId: number): void;
  (e: "diagnostic", row: any): void;
  (e: "bulk"): void;
  (e: "scan"): void;
  (e: "probe"): void;
}>();

const TITLES: Record<string, string> = {
  page: "页面",
  element: "元素",
  state: "页面状态",
  case: "用例",
};

const RESULT_LABELS: Record<
  string,
  { label: string; type: "success" | "danger" | "info" }
> = {
  PASS: { label: "通过", type: "success" },
  FAIL: { label: "失败", type: "danger" },
  SKIPPED: { label: "跳过", type: "info" },
  INTERRUPTED: { label: "中断", type: "danger" },
};

function formatTime(value: string) {
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}
</script>

<template>
  <div class="section-toolbar">
    <slot name="filters" />
    <span class="muted">{{ rows.length }} 个{{ TITLES[props.kind] }}</span>
    <el-button
      v-if="canWrite"
      :type="kind === 'case' ? 'primary' : undefined"
      @click="emit('create')"
      >＋ 新建{{ TITLES[props.kind] }}</el-button
    >
    <el-button v-if="canWrite && kind === 'element'" @click="emit('bulk')"
      >批量替换引用</el-button
    >
    <el-button
      v-if="canWrite && kind === 'element'"
      type="primary"
      plain
      @click="emit('scan')"
      >扫描 / 拾取元素</el-button
    >
    <el-button v-if="canWrite && kind === 'state'" @click="emit('probe')"
      >状态覆盖探测</el-button
    >
  </div>
  <el-table
    :data="rows"
    :row-key="kind === 'case' ? 'id' : undefined"
    :empty-text="kind === 'case' ? '暂无用例' : '尚未配置，点击右上方添加'"
  >
    <el-table-column v-if="kind === 'case'" label="用例名称" min-width="220">
      <template #default="{ row }">
        <strong class="case-name">{{ row.name }}</strong>
        <div class="case-detail muted">
          {{ row.step_count ?? 0 }} 步<span v-if="row.sections?.length">
            · {{ row.sections.length }} 个板块</span
          >
        </div>
      </template>
    </el-table-column>
    <el-table-column v-else prop="name" label="业务名称" min-width="150" />
    <el-table-column
      v-if="kind === 'page'"
      prop="path"
      label="页面路径"
      min-width="140"
    />
    <el-table-column
      v-if="kind === 'element'"
      prop="locator_value"
      label="当前主定位"
      min-width="200"
      show-overflow-tooltip
    />
    <el-table-column
      v-if="kind === 'state'"
      prop="code"
      label="状态标识"
      min-width="150"
    />
    <el-table-column label="状态" width="85">
      <template #default="{ row }">
        <el-tag size="small" :type="row.enabled ? 'success' : 'info'">{{
          row.archived_at ? "已归档" : row.enabled ? "启用" : "停用"
        }}</el-tag>
      </template>
    </el-table-column>
    <el-table-column v-if="kind === 'case'" label="最近执行" width="176">
      <template #default="{ row }">
        <template v-if="latestCaseResults?.[row.id]">
          <div class="case-result">
            <el-tag
              size="small"
              :type="
                RESULT_LABELS[latestCaseResults[row.id]!.status]?.type ?? 'info'
              "
            >
              {{
                RESULT_LABELS[latestCaseResults[row.id]!.status]?.label ??
                latestCaseResults[row.id]!.status
              }}
            </el-tag>
            <el-button
              link
              type="primary"
              :aria-label="`查看任务 #${latestCaseResults[row.id]!.taskId} 的执行结果`"
              @click="emit('open-result', latestCaseResults[row.id]!.taskId)"
              >#{{ latestCaseResults[row.id]!.taskId }}</el-button
            >
          </div>
          <div
            v-if="latestCaseResults[row.id]!.finishedAt"
            class="case-detail muted"
          >
            {{ formatTime(latestCaseResults[row.id]!.finishedAt!) }}
          </div>
        </template>
        <span v-else-if="latestCaseResults === undefined" class="muted"
          >读取中</span
        >
        <span v-else-if="latestCaseResults === null" class="muted"
          >结果暂不可用</span
        >
        <span v-else class="muted">尚无执行结果</span>
      </template>
    </el-table-column>
    <el-table-column v-if="kind === 'case'" label="操作" width="184">
      <template #default="{ row }">
        <div class="case-actions">
          <el-button text type="primary" @click="emit('step', row)">
            {{ canWrite && !row.archived_at ? "编排步骤" : "查看步骤" }}
          </el-button>
          <el-dropdown
            trigger="click"
            placement="bottom-end"
            :persistent="false"
          >
            <el-button text :aria-label="`${row.name}的更多操作`">
              更多<el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-if="canWrite && !row.archived_at" @click="emit('copy', row)"
                  >复制用例</el-dropdown-item
                >
                <el-dropdown-item @click="emit('versions', row)"
                  >历史版本</el-dropdown-item
                >
                <el-dropdown-item v-if="canWrite && !row.archived_at" @click="emit('edit', row)"
                  >编辑用例</el-dropdown-item
                >
                <el-dropdown-item
                  v-if="canWrite && row.enabled"
                  divided
                  class="case-disable-action"
                  @click="emit('disable', row)"
                >
                  停用
                </el-dropdown-item>
                <template v-if="canManage">
                  <el-dropdown-item v-if="row.archived_at" @click="emit('manage',row,'restore')">恢复归档用例</el-dropdown-item>
                  <el-dropdown-item v-else @click="emit('manage',row,'archive')">归档用例</el-dropdown-item>
                  <el-dropdown-item v-if="!row.archived_at && !row.enabled" @click="emit('manage',row,'enable')">启用用例</el-dropdown-item>
                  <el-dropdown-item divided class="case-disable-action" @click="emit('manage',row,'purge')">永久删除</el-dropdown-item>
                </template>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </template>
    </el-table-column>
    <el-table-column
      v-else
      label="操作"
      :width="(kind === 'element' ? 250 : 150) + (canManage ? 100 : 0)"
    >
      <template #default="{ row }">
        <el-button
          v-if="kind === 'element' && canWrite"
          text
          type="primary"
          :disabled="!row.enabled"
          @click="emit('diagnostic', row)"
          >定位诊断</el-button
        >
        <el-button v-if="canWrite" text @click="emit('edit', row)"
          >编辑</el-button
        >
        <el-button
          v-if="canWrite"
          text
          type="danger"
          @click="emit('disable', row)"
          :disabled="!row.enabled"
          >停用</el-button
        >
        <el-button v-if="canManage" text type="danger" @click="emit('manage',row,'purge')">永久删除</el-button>
      </template>
    </el-table-column>
  </el-table>
</template>

<style scoped>
.case-name {
  color: var(--el-text-color-primary);
  font-weight: 600;
}

.case-detail {
  font-size: 12px;
}

.case-result,
.case-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.case-disable-action {
  color: var(--el-color-danger);
}
</style>
