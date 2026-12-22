<script setup lang="ts">
// ElementScan.vue　元素资源采集对话框。
// 支持整页扫描和交互拾取，用户确认后才导入资源库。

import { computed, onBeforeUnmount, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, errorMessage } from "../api";

/**
 * 元素采集：批量扫描（无窗口）与点选拾取（真窗口）。
 *
 * 两件事共用同一套后端采集脚本，差别只在"什么时候停下来取结果"：
 * 扫描是一次性全收，拾取是等人在窗口里开弹窗/翻页之后，要么点一个、要么整屏收。
 *
 * **为什么必须有窗口模式**：`el-dialog` 里的表单在弹窗没打开前根本不在 DOM 里，
 * 而 A 的写用例全在弹窗里。截图点选也做不到滚动、翻页、进弹窗这三件事。
 */

const props = defineProps<{ projectId: number; pages: any[]; canWrite: boolean }>();
const emit = defineEmits<{ (e: "imported"): void }>();

const open = defineModel<boolean>("open", { default: false });

const pageId = ref<number | null>(null);
const role = ref("");
const roles = ref<any[]>([]);
const scanning = ref(false);
const importing = ref(false);
const result = ref<any>(null);
const selected = ref<any[]>([]);
const filter = ref<"all" | "selectable">("selectable");

const pick = ref<any>(null);
const tableRef = ref<any>(null);
let timer: any = null;

// 先整理候选元素供用户筛选，勾选结果决定实际导入范围。
const candidates = computed(() => {
  const rows = result.value?.candidates || [];
  return filter.value === "selectable" ? rows.filter((row: any) => row.selectable) : rows;
});
const selectedCount = computed(() => selected.value.length);

// region 界面元素 · 扫描候选元素与确认导入
async function ensureRoles() {
  if (roles.value.length) return;
  const page = await api("get", `/projects/${props.projectId}/roles?page=1&page_size=100`);
  roles.value = page.items || [];
  if (!role.value && roles.value.length) role.value = roles.value[0].role_key;
}

function reset() {
  result.value = null;
  selected.value = [];
  filter.value = "selectable";
}

function loadPages() {
  if (!pageId.value && props.pages.length) pageId.value = props.pages[0].id;
}

async function runScan() {
  // 元素扫描结果随页面和登录角色变化。先保留候选项，用户可以排除无关控件。
  if (!pageId.value || !role.value) return ElMessage.warning("先选页面和角色");
  scanning.value = true;
  try {
    const data = await api("post", `/projects/${props.projectId}/elements/scan`, {
      page_id: pageId.value,
      role: role.value,
    });
    result.value = data;
    // 默认不勾：让"要导入哪些"是一个显式决定。勾上的判据是"定位唯一且当前可用"，
    // 表格行内重复的那些执行时必然 LOCATOR_NOT_UNIQUE，不该被顺手带进元素库。
    selected.value = [];
    tableRef.value?.clearSelection();
    ElMessage.success(
      `扫到 ${data.stats.candidates} 条候选，其中 ${data.stats.selectable} 条可导入` +
        (data.stats.unaddressable ? `，${data.stats.unaddressable} 条无唯一地址` : ""),
    );
  } catch (error) {
    ElMessage.error(errorMessage(error));
  } finally {
    scanning.value = false;
  }
}

function onSelection(rows: any[]) {
  selected.value = rows;
}

function selectAll() {
  if (!tableRef.value) return ElMessage.warning("先扫描");
  candidates.value.forEach((row: any) => tableRef.value.toggleRowSelection(row, true));
}

function clearSelection() {
  tableRef.value?.clearSelection();
  selected.value = [];
}

// 界面元素 · 提交勾选的候选控件
// 确认导入时只发送选中项。同名元素可能被更新，父组件需要重新加载完整列表。
async function importSelected() {
  if (!selected.value.length) return ElMessage.warning("先勾选要导入的元素");
  importing.value = true;
  try {
    const data = await api("post", `/projects/${props.projectId}/elements/import`, {
      page_id: pageId.value,
      items: selected.value,
    });
    const rejected = data.rejected?.length
      ? `；${data.rejected.length} 条被拒（${data.rejected[0].message}）`
      : "";
    ElMessage.success(`新增 ${data.created} 条，更新 ${data.updated} 条${rejected}`);
    emit("imported");
    clearSelection();
  } catch (error) {
    ElMessage.error(errorMessage(error));
  } finally {
    importing.value = false;
  }
}
// endregion

// region 界面元素 · 点选拾取与会话清理
async function startPick() {
  if (!pageId.value || !role.value) return ElMessage.warning("先选页面和角色");
  try {
    pick.value = await api("post", `/projects/${props.projectId}/elements/pick/start`, {
      page_id: pageId.value,
      role: role.value,
    });
    ElMessage.info("已打开浏览器窗口：在里面滚到目标页、点开弹窗，然后回这里点「采集当前窗口」");
    pollPick();
  } catch (error) {
    ElMessage.error(errorMessage(error));
  }
}

// 拾取窗口由后台维护，当前页面定期获取最新状态和选中的目标。
// 每次启动拾取只保留一个轮询定时器，后端会话结束或请求失败时停止查询。
function pollPick() {
  clearInterval(timer);
  timer = setInterval(async () => {
    if (!pick.value?.session_id) return;
    try {
      pick.value = await api(
        "get",
        `/projects/${props.projectId}/elements/pick/${pick.value.session_id}`,
      );
      if (["CLOSED", "ERROR", "CLOSING"].includes(pick.value.status)) {
        clearInterval(timer);
        timer = null;
      }
    } catch {
      clearInterval(timer);
      timer = null;
    }
  }, 1500);
}

async function captureAll() {
  if (!pick.value?.session_id) return;
  try {
    await api(
      "post",
      `/projects/${props.projectId}/elements/pick/${pick.value.session_id}/command`,
      { action: "capture_all" },
    );
    // capture_all 是异步的：等下一轮轮询把结果带回来
    setTimeout(() => mergePick(), 1200);
  } catch (error) {
    ElMessage.error(errorMessage(error));
  }
}

async function mergePick() {
  if (!pick.value?.session_id) return;
  try {
    const data = await api(
      "get",
      `/projects/${props.projectId}/elements/pick/${pick.value.session_id}`,
    );
    pick.value = data;
    const rows: any[] = data.candidates || [];
    if (!rows.length) return ElMessage.info("这一屏还没采到元素，先在窗口里把弹窗打开");
    const seen = new Set((result.value?.candidates || []).map((row: any) => row.name));
    const fresh = rows.filter((row: any) => !seen.has(row.name));
    result.value = {
      ...(result.value || { stats: {} }),
      role: data.role,
      page: data.page,
      stats: {
        ...(result.value?.stats || {}),
        candidates: (result.value?.candidates || []).length + fresh.length,
        selectable:
          (result.value?.candidates || []).filter((row: any) => row.selectable).length +
          fresh.filter((row: any) => row.selectable).length,
        picked: true,
      },
      candidates: [...(result.value?.candidates || []), ...fresh],
    };
    ElMessage.success(`从窗口收下 ${fresh.length} 条（去重后）`);
  } catch (error) {
    ElMessage.error(errorMessage(error));
  }
}

async function stopPick() {
  if (!pick.value?.session_id) return;
  try {
    await api("post", `/projects/${props.projectId}/elements/pick/${pick.value.session_id}/stop`, {});
  } catch {
    /* 窗口已经关了也会走到这里，不算错误 */
  }
  pick.value = null;
  clearInterval(timer);
  timer = null;
}

async function onOpen() {
  reset();
  await ensureRoles();
  await loadPages();
}

// 关闭对话框时收尾，避免继续轮询用户已经退出的拾取操作。
function onClosed() {
  clearInterval(timer);
  timer = null;
  if (pick.value) stopPick();
}

onBeforeUnmount(onClosed);
// endregion
</script>

<template>
  <el-dialog
    v-model="open"
    title="元素采集：扫描 / 点选"
    width="1080px"
    destroy-on-close
    @open="onOpen"
    @closed="onClosed"
  >
    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="扫描是无窗口的一次性全收（看得见已经渲染的元素）；点选会真的弹出一个浏览器窗口，用来进弹窗、翻页。"
    />
    <el-form inline label-width="60px" class="scan-form" :disabled="!canWrite">
      <el-form-item label="页面">
        <el-select v-model="pageId" filterable placeholder="选择页面" style="width: 260px">
          <el-option
            v-for="item in pages"
            :key="item.id"
            :label="`${item.name}（${item.path}）`"
            :value="item.id"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="角色">
        <el-select v-model="role" placeholder="选择身份" style="width: 180px">
          <el-option
            v-for="item in roles"
            :key="item.role_key"
            :label="item.role_key"
            :value="item.role_key"
          />
        </el-select>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="scanning" @click="runScan">扫描（无窗口）</el-button>
        <el-button :disabled="!!pick" @click="startPick">点选拾取（开窗口）</el-button>
      </el-form-item>
    </el-form>
    <p class="muted" style="margin: 4px 0 10px">
      角色不是可选项：不同角色看到的 DOM 不同（按钮会被权限指令直接删掉），
      「审计看不到新增设备」这类边界只能靠换角色扫出来。
    </p>

    <el-alert
      v-if="pick"
      :type="pick.status === 'READY' ? 'success' : pick.status === 'ERROR' ? 'error' : 'warning'"
      :closable="false"
      show-icon
      :title="`拾取会话 ${pick.status} · ${pick.message || '启动中…'}`"
    >
      <div class="pick-actions">
        <el-button size="small" :disabled="pick.status !== 'READY'" @click="captureAll"
          >采集当前窗口</el-button
        >
        <el-button size="small" @click="stopPick">结束并关闭窗口</el-button>
        <span class="muted">窗口地址：{{ pick.url || "登录中…" }}</span>
      </div>
    </el-alert>

    <template v-if="result">
      <div class="section-toolbar">
        <span class="muted">
          {{ result.page?.name }} · {{ result.role }} · 候选 {{ result.candidates?.length || 0 }} 条 ·
          已选 {{ selectedCount }} 条
        </span>
        <el-radio-group v-model="filter" size="small">
          <el-radio-button value="selectable">只看可导入</el-radio-button>
          <el-radio-button value="all">全部</el-radio-button>
        </el-radio-group>
        <el-button size="small" @click="selectAll">全选当前</el-button>
        <el-button size="small" @click="clearSelection">清空</el-button>
        <el-button
          type="primary"
          size="small"
          :loading="importing"
          :disabled="!canWrite || !selectedCount"
          @click="importSelected"
          >导入选中</el-button
        >
      </div>
      <el-table
        :data="candidates"
        height="380"
        size="small"
        v-loading="scanning"
        @selection-change="onSelection"
        ref="tableRef"
        empty-text="没有候选：换个角色、换个页面，或者用点选拾取先进弹窗"
      >
        <el-table-column type="selection" width="42" :selectable="(row: any) => row.selectable" />
        <el-table-column prop="name" label="名称" min-width="210" show-overflow-tooltip />
        <el-table-column prop="control_type" label="控件" width="120" />
        <el-table-column label="主定位" min-width="280" show-overflow-tooltip>
          <template #default="{ row }">
            <code>{{ row.locator_type }}={{ row.locator_value }}</code>
          </template>
        </el-table-column>
        <el-table-column label="备用" width="60">
          <template #default="{ row }">{{ row.locators?.length || 0 }}</template>
        </el-table-column>
        <el-table-column label="次数" width="60">
          <template #default="{ row }">{{ row.occurrences }}</template>
        </el-table-column>
        <el-table-column label="结论" min-width="300">
          <template #default="{ row }">
            <el-tag v-if="row.existing_element_id" size="small" type="info" style="margin-right: 4px"
              >已存在</el-tag
            >
            <el-tag v-if="row.selectable" size="small" type="success">可导入</el-tag>
            <el-tag v-else size="small" type="warning">跳过</el-tag>
            <span class="muted" style="margin-left: 6px">{{ row.reason || "" }}</span>
          </template>
        </el-table-column>
      </el-table>
    </template>
  </el-dialog>
</template>

<style scoped>
.scan-form {
  margin-top: 12px;
}
.pick-actions {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 6px;
}
.section-toolbar {
  display: flex;
  gap: 8px;
  align-items: center;
  margin: 10px 0;
}
</style>
