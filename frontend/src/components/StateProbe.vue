<script setup lang="ts">
// StateProbe.vue　页面状态试验窗口。
// 用当前条件观察页面，帮助测试人员选择合适的期望文本。

import { ref } from "vue";
import { ElMessage } from "element-plus";
import { api, errorMessage } from "../api";

/**
 * 状态枚举探测（C29）：回答"这套系统的状态机我到底测全了没有"。
 *
 * 两条人工枚举永远发现不了的事实：
 * - **死状态**：状态机里定义了，但库里从来没有一行取这个值（功能没做完，或说明书错了）；
 * - **幽灵状态**：库里有行取这个值，但状态机定义里没有（列表页渲染不出来，筛选条件里也没有它）。
 *
 * 做成分析面板而不是关键字：它不需要浏览器、不需要环境租约，只要一次只读 GROUP BY。
 * 放进步骤编辑器里只会增加"配置负担"。
 */

const props = defineProps<{ projectId: number }>();
const open = defineModel<boolean>("open", { default: false });

const table = ref("asset_loan");
const column = ref("loan_status");
const expectedText = ref("");
const busy = ref(false);
const result = ref<any>(null);

// 运行后展示实测信息，便于核对当前页面有没有达到设想的状态。
async function run() {
  if (!table.value || !column.value) return ElMessage.warning("表和列都要填");
  busy.value = true;
  try {
    const expected = expectedText.value
      .split(/[\s,，、]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    result.value = await api("post", `/projects/${props.projectId}/state-probe`, {
      table: table.value,
      column: column.value,
      expected,
    });
  } catch (error) {
    ElMessage.error(errorMessage(error));
  } finally {
    busy.value = false;
  }
}

// 将观察值带回配置前需确认它符合业务需求，当前显示的文字未必就是正确答案。
function useObserved() {
  if (!result.value) return;
  expectedText.value = result.value.observed.map((item: any) => item.value).join(" ");
  ElMessage.info("已把库里实际出现的值填进 expected，再点一次探测就能看差异");
}
</script>

<template>
  <el-dialog v-model="open" title="状态覆盖探测" width="760px" destroy-on-close>
    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="只读：一次 SELECT ... GROUP BY，不写库、不占环境。expected 留空时只报实际出现过的值。"
    />
    <el-form inline label-width="52px" class="probe-form">
      <el-form-item label="表">
        <el-input v-model="table" style="width: 200px" placeholder="asset_loan" />
      </el-form-item>
      <el-form-item label="列">
        <el-input v-model="column" style="width: 180px" placeholder="loan_status" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="busy" @click="run">探测</el-button>
      </el-form-item>
    </el-form>
    <el-form-item label="expected（状态机里定义的值，空格/逗号分隔）">
      <el-input
        v-model="expectedText"
        type="textarea"
        :rows="2"
        placeholder="SUBMITTED APPROVED REJECTED BORROWED RETURNED CANCELLED"
      />
    </el-form-item>

    <template v-if="result">
      <div class="probe-summary">
        <el-tag :type="result.verdict?.complete ? 'success' : 'warning'">
          共 {{ result.total }} 行 / {{ result.distinct }} 个取值
        </el-tag>
        <el-tag v-if="result.null_rows" type="info">NULL {{ result.null_rows }} 行</el-tag>
        <el-tag v-if="result.truncated" type="danger">结果被上限截断</el-tag>
        <el-button size="small" @click="useObserved">把实际值填进 expected</el-button>
      </div>
      <p class="muted">{{ result.verdict?.note }}</p>
      <el-row :gutter="12">
        <el-col :span="12">
          <h4>实际出现过的值</h4>
          <el-table :data="result.observed" size="small" height="220" empty-text="库里没有任何行">
            <el-table-column prop="value" label="值" />
            <el-table-column prop="rows" label="行数" width="90" />
            <el-table-column label="对照" width="90">
              <template #default="{ row }">
                <el-tag
                  v-if="result.expected?.length"
                  size="small"
                  :type="result.expected.includes(row.value) ? 'success' : 'warning'"
                  >{{ result.expected.includes(row.value) ? "已声明" : "幽灵" }}</el-tag
                >
              </template>
            </el-table-column>
          </el-table>
        </el-col>
        <el-col :span="12">
          <h4>死状态（定义过，库里没有）</h4>
          <el-table :data="(result.dead || []).map((v: string) => ({ value: v }))" size="small" height="220"
            empty-text="没有死状态">
            <el-table-column prop="value" label="值" />
          </el-table>
        </el-col>
      </el-row>
      <h4 style="margin-top: 12px">SQL（只读，原样落进证据）</h4>
      <code class="sql">{{ result.sql }}</code>
    </template>
  </el-dialog>
</template>

<style scoped>
.probe-form {
  margin-top: 12px;
}
.probe-summary {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 6px;
}
.sql {
  display: block;
  padding: 8px;
  background: var(--el-fill-color-light);
  border-radius: 4px;
  font-size: 12px;
  word-break: break-all;
}
</style>
