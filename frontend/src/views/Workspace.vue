<script setup lang="ts">
/**
 * 测试工作台主视图（Workspace.vue）。
 *
 * 职责概述：
 * 1. 管理当前项目上下文与四大主舞台切换（用例编排与自动生成 / 任务提交与历史执行 / 需求覆盖矩阵 / 环境、数据源与角色凭据配置）。
 * 2. 管理浮层资源库抽屉（页面、元素扫描与拾取、页面状态、准备模板、数据集）及项目协作成员、归档恢复与域包导入导出。
 * 3. 在执行页校验启用步骤状态，携带 Idempotency-Key 与 restore_after_task 策略提交自动化测试任务（createTask）并跳转独立任务详情页。
 */

// 编辑前复制表单数据，避免用户取消操作时列表里的原始记录已经被改动。
function clone<T>(value: T): T {
  return value === undefined ? value : JSON.parse(JSON.stringify(value));
}
import { computed, onMounted, ref, watch } from "vue";
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, all, download, errorMessage } from "../api";
import { advancedMode, showSecondaryProjectTools } from "../uiState";
import { useSession } from "../session";
import StepEditor from "../components/StepEditor.vue";
import CaseGenerator from "../components/CaseGenerator.vue";
import { positiveId } from "../navigation";
import LocatorCheck from "../components/LocatorCheck.vue";
import TaskHistory from "../components/TaskHistory.vue";
import TemplateManager from "../components/TemplateManager.vue";
import VisualReview from "../components/VisualReview.vue";
import ProjectDashboard from "../components/ProjectDashboard.vue";
import DefectList from "../components/DefectList.vue";
import ScheduleList from "../components/ScheduleList.vue";
import AuthzPanel from "../components/AuthzPanel.vue";
import RequirementMatrix from "../components/RequirementMatrix.vue";
import AssetTable from "../components/AssetTable.vue";
import { manageResource } from "../lifecycle";
import ElementScan from "../components/ElementScan.vue";
import StateProbe from "../components/StateProbe.vue";
const route = useRoute(),
  router = useRouter();
const session = useSession();
const diagnosticElement = ref<any>(null);

const projects = ref<any[]>([]),
  selected = ref<any>(null),
  pages = ref<any[]>([]),
  elements = ref<any[]>([]),
  states = ref<any[]>([]),
  cases = ref<any[]>([]),
  secrets = ref<any[]>([]);

const PROJECT_GROUPS: Record<string, string> = {
  A: "资产维修",
  VARIANT: "环境变体",
  SELFCHECK: "平台自检",
};
const projectGroups = computed(() => {
  const groups = new Map<string, any[]>();
  for (const project of projects.value) {
    const key = project.sut_key || "A";
    const items = groups.get(key) ?? [];
    items.push(project);
    groups.set(key, items);
  }
  return [...groups].map(([key, items]) => ({ key, label: PROJECT_GROUPS[key] ?? key, items }));
});
function projectLabel(project: any) {
  const suffix = project.archived_at ? " · 已归档" : !project.enabled ? " · 已停用" : "";
  const environmentName = project.env_code ? ` · ${project.env_code}` : "";
  return `${project.name} · #${project.id}${environmentName}${suffix}`;
}
// 一级页签负责切换工作内容，资源库弹窗里的页面、元素等另有独立导航。
const MAIN_STAGES = [
  { name: "cases", label: "用例" },
  { name: "tasks", label: "执行" },
  { name: "requirements", label: "需求覆盖" },
  { name: "environment", label: "环境与凭据" },
];
const RESOURCE_TABS = [
// 资源库页签决定表单类型。页面与其下的元素、状态共享选中项目。
  { name: "pages", label: "页面" },
  { name: "elements", label: "元素" },
  { name: "states", label: "页面状态" },
  { name: "templates", label: "准备模板" },
  { name: "datasets", label: "数据集" },
];
const POLICY_TABS = [
  { name: "schedules", label: "定时回归", manage: true },
  { name: "authz", label: "接口越权（批量）" },
];
const ADVANCED_TABS = ["dashboard", "defects", "visual"];

const legacyNav = computed(() => route.query.legacy === "1");
// 高级视图开关只认 URL（?advanced=1），菜单里不再提供切换入口。
// 状态仍然放在共享模块里：结果面板是另一个组件，两边各读一次 URL 会错位。
watch(
  () => route.query.advanced,
  (value) => {
    if (value === "1") advancedMode.value = true;
    else if (value === "0") advancedMode.value = false;
  },
);

/** 环境与凭据这一舞台本身就是三段：环境 / 数据源与清理 / 凭据。
 *  三段总是一起改（换环境就要换数据源与凭据），所以放在同一页；
 *  但一次只显示一段——原来五块竖排 3300px，演示时得一直滚。 */
const envTab = ref<"env" | "data" | "secrets">("env");

const assetDrawer = ref(false);
const resourceTab = ref("elements");
const resourceQuery = ref("");
const datasets = ref<any[]>([]);
const environmentId = ref<number>();
const projectHistory = ref(false);
const inactiveProjects = ref<any[]>([]);
const activeResource = computed(() => (legacyNav.value ? tab.value : resourceTab.value));
const resourceRows = computed(() => {
  const rows = currentRows.value as any[];
  const query = resourceQuery.value.trim().toLowerCase();
  if (!query) return rows;
  return rows.filter((row: any) =>
    [row.name, row.path, row.locator_value, row.code, row.page_key]
      .filter(Boolean)
      .join(" ")
      .toLowerCase()
      .includes(query),
  );
});
// 打开资源库时选择需要的资源类型，后续查询使用当前项目范围。
function openResource(name = resourceTab.value) {
  resourceTab.value = name;
  resourceQuery.value = "";
  assetDrawer.value = true;
}

function stageFromQuery(value: unknown) {
  if (MAIN_STAGES.some((stage) => stage.name === value)) return value as string;
  if (
    legacyNav.value &&
    typeof value === "string" &&
    (ADVANCED_TABS.includes(value) || RESOURCE_TABS.some((item) => item.name === value))
  )
    return value;
  return "cases";
}

// 从页签入口切换时，先询问正在编辑的内容能否丢弃。用户取消后，
// 后面的选中页签和路由都不应变化。
async function goto(name: string) {
  if (!(await closeSteps()) || tab.value === name) return;
  tab.value = name;
  void router.replace({ query: { ...route.query, tab: name === "cases" ? undefined : name } });
}

const tab = ref(stageFromQuery(route.query.tab)),
  busy = ref(false),
  environment = ref<any>({
    base_url: "http://127.0.0.1",
    allowed_origins: ["http://127.0.0.1"],
    description: "",
  }),
  originText = ref("");
function siteOrigin(address: string) {
  try {
    const url = new URL(address.trim());
    if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password)
      return url.origin;
  } catch { /* 地址输入中 */ }
  return "";
}
const baseOrigin = computed(() => siteOrigin(environment.value.base_url));
function extraOrigins(env: any) {
  return env.allowed_origins.filter((s: string) => siteOrigin(s) !== siteOrigin(env.base_url)).join("\n");
}
// 项目级数据源与清理范围：这两块原来只能写脚本改 profile，
// 而 profile 的 PUT 是整体替换——编程改一次就可能把别的字段清掉。
const profile = ref<any>({});
const datasource = ref<any>({
  enabled: false,
  host: "127.0.0.1",
  port: 3306,
  database: "",
  user: "",
  secret_name: "",
  max_rows: 500,
});
const cleanupScope = ref<any>({ tables: [], max_rows: 200 });
const cleanupResult = ref<any>(null);
const cleanupRules = ref([{ table: "", where: "" }]);
const modal = ref(false),
  kind = ref("project"),
  editing = ref<any>(null),
  form = ref<any>({}),
  selectedCases = ref<number[]>([]),
  // 执行页的「新建用例」：保存后要留在执行页，把启用状态的新用例追加到已选末尾。
  // 用标志位而不是看当前 tab：保存过程中 tab 不变，但"从哪打开的"才是真正的意图。
  caseFromRun = ref(false),
  stepCase = ref<any>(null),
  // 步骤编辑器是从哪儿打开的：执行页要回执行页，用例列表要回用例列表。
  stepOrigin = ref<"cases" | "run">("cases");
const stepEditor = ref<InstanceType<typeof StepEditor> | null>(null);
const titles: Record<string, string> = {
  project: "项目",
  page: "页面",
  element: "元素",
  state: "页面状态",
  case: "用例",
  secret: "凭据",
};
const modalTitle = computed(() => titles[kind.value] || "配置");
const currentRows = computed(() =>
  activeResource.value === "pages"
    ? pages.value
    : activeResource.value === "elements"
      ? elements.value
      : states.value,
);
const currentKind = computed<"page" | "element" | "state">(() => {
  if (activeResource.value === "elements") return "element";
  if (activeResource.value === "states") return "state";
  return "page";
});
const latestCaseResults = computed(() =>
  Object.fromEntries(
    cases.value
      .filter((row) => row.last_result)
      .map((row) => [
        row.id,
        {
          status: row.last_result.last_status,
          taskId: row.last_result.last_task_id,
          finishedAt: row.last_result.last_finished_at,
        },
      ]),
  ),
);

// region 执行任务 · 执行清单与生成用例回填
// 执行页的已选列表要能逐条进编排，所以按 id 取回整行；顺序就是 chosen 的顺序。
// 把执行页选择的用例编号还原为有顺序的展示对象，便于提交前逐条检查。
const selectedCaseItems = computed(() => {
  // Map 用用例编号快速找回整行数据。
  // 按 selectedCases 中的编号顺序逐个查找，才能保留用户的选择顺序。
  const rows = new Map(cases.value.map((item) => [item.id, item]));
  return selectedCases.value.map((id) => rows.get(id)).filter(Boolean);
});
// 只创建名称而没有启用步骤的用例仍然待编排，不能因为列表里已有记录就提交。
const hasUnreadyCases = computed(() =>
  selectedCaseItems.value.some((item) => !item.enabled_step_count),
);
const caseQuery = ref("");
const generator = ref<InstanceType<typeof CaseGenerator> | null>(null);
const generating = ref(false);
// 自动生成并保存后回到工作台，刷新用例列表，让新记录可以继续编辑和执行。
async function generatedCase(row: { name: string }) {
  generating.value = false;

  // 保存完成后用新用例名称填入筛选框，刷新列表时能直接找到刚才生成的用例。
  caseQuery.value = row.name;
  caseState.value = "";
  await load();
}
const caseState = ref<"" | "enabled" | "disabled" | "archived">("");
const matchingCases = computed(() => {
  const query = caseQuery.value.trim().toLowerCase();
  return cases.value.filter(
    (item) =>
      (!query || item.name.toLowerCase().includes(query)) &&
      (caseState.value === "archived"
        ? !!item.archived_at
        : !item.archived_at && (!caseState.value || item.enabled === (caseState.value === "enabled"))),
  );
});
const projectLoading = ref(false);
const configurationProjectId = ref<number | null>(null);

// 配置加载完成与“配置属于当前项目”要一起检查，避免编辑上一项目的环境地址。
const configurationReady = computed(
  () =>
    configurationProjectId.value !== null && configurationProjectId.value === selected.value?.id,
);
const stepResourcesReady = ref(false);
const stepResourcesLoading = ref(false);
// endregion

// region 登录路径与角色绑定
/** 当前项目的逻辑角色键；只把 role_key 交给步骤编辑器，凭据引用留在后端。 */
const loginRoles = ref<string[]>([]);
const paths = ref({ login_path: "/login", success_path: "/index" });
const legacyLogin = computed(() => Boolean(profile.value?.login_strategy?.username));
const pathsChanged = computed(() => legacyLogin.value ||
  paths.value.login_path !== (profile.value?.login_strategy?.login_path ?? "/login") ||
  paths.value.success_path !== (profile.value?.login_strategy?.success_path ?? "/index"));
async function updatePaths() {
  if (!canManage.value || busy.value) return;
  const id = selected.value.id;
  busy.value = true;
  try {
    const saved = await api("put", `/projects/${id}/login-paths`, paths.value);
    if (id === selected.value?.id) {
      profile.value.login_strategy = saved;
      ElMessage.success("已更新本项目所有角色的登录路径");
    }
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
const account = ref({ role_key: "", username: "", password: "" });
async function bindAccount() {
  if (!canManage.value || busy.value) return;

  // 等待请求期间用户可能切换项目，因此先记下本次操作开始时的项目编号。
  const id = selected.value.id;
  busy.value = true;
  try {
    await api("post", `/projects/${id}/login-accounts`, { ...account.value, paths: paths.value });
    if (selected.value?.id === id) {
      account.value = { role_key: "", username: "", password: "" };
      await load();
      ElMessage.success("登录角色已绑定");
    }
  } catch (error) {
    ElMessage.error(errorMessage(error));
  } finally {
    busy.value = false;
  }
}
// endregion

// region 项目选择与维护
async function refreshProjects() {
  projects.value = await all(isAdmin.value ? "/projects?include_disabled=1" : "/projects");
  if (projectHistory.value) await loadInactiveProjects();
}
async function loadInactiveProjects() {
  try {
    const rows = await all("/projects?include_disabled=1");
    inactiveProjects.value = rows.filter((p) => p.role === "owner" && (!p.enabled || p.archived_at));
    projectHistory.value = true;
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

async function refreshSelection() {
  await refreshProjects();
  const project = projects.value.find((p) => p.id === selected.value?.id) ?? projects.value[0];
  if (project?.id !== selected.value?.id) {
    if (project) await selectProject(project.id);
    else {
      ++loadVersion;
      selected.value = null;
      await router.replace({ query: { ...route.query, project: undefined } });
    }
  }
}

async function manage(kind: string, row: any, action: string) {
  const project = kind === "project" ? row : selected.value;
  if (!project || project.role !== "owner") return;
  if (kind === "project" && selected.value?.id === row.id && !(await canDiscardSteps())) return;
  if (!(await manageResource(project.id, kind, row, action))) return;
  try {
    if (kind === "project") {
      if (selected.value?.id === row.id) stepCase.value = null;
      await refreshSelection();
      if (action === "enable") projectHistory.value = false;
    } else if (project.id === selected.value?.id) await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

// 项目设置菜单按命令分发，资料编辑复用表单，停用和归档各自处理确认流程。
function projectCommand(action: string) {
  if (action === "edit") open("project", selected.value);
  else if (action === "disable") void disable("project", selected.value);
  else void manage("project", selected.value, action);
}

async function choose(project: any) {
  account.value = { role_key: "", username: "", password: "" };
  selected.value = project;
  if (tab.value === "schedules" && !canManage.value) tab.value = "cases";

  // 编辑器和资源弹窗都可能引用旧项目的元素。清空它们后再加载新项目，
  // 防止将旧编号提交给新项目。
  // 换项目就退出上一个项目的步骤编辑器：编辑器里的元素、状态全是按项目取的
  stepCase.value = null;
  stepOrigin.value = "cases";
  assetDrawer.value = false;
  diagnosticElement.value = null;
  modal.value = false;
  memberOpen.value = false;
  versionsOpen.value = false;
  bulkOpen.value = false;

  // 重置环境、角色和凭据等配置，在新数据到达前不沿用旧项目的值。
  configurationProjectId.value = null;
  environment.value = { base_url: "", allowed_origins: [], description: "" };
  environmentId.value = undefined;
  datasets.value = [];
  originText.value = "";
  profile.value = {};
  datasource.value = {};
  cleanupScope.value = { tables: [], max_rows: 200 };
  cleanupRules.value = [{ table: "", where: "" }];
  cleanupResult.value = null;

  // 执行清单与搜索条件也属于原项目。切换后清空的是页面状态，不会删除服务器中的用例。
  selectedCases.value = [];
  caseQuery.value = "";
  caseState.value = "";
  stepResourcesReady.value = false;
  loginRoles.value = [];
  pages.value = [];
  cases.value = [];
  elements.value = [];
  states.value = [];
  secrets.value = [];
  await load();
}
// endregion

// region 域包导入导出与成员管理
// 域包：把一个项目的域知识整包搬走再落地。只带局部编号，不带数据库 id。
const packInput = ref<HTMLInputElement | null>(null);
async function exportPack() {
  if (!selected.value) return;
  try {
    const name = `domain-pack-${selected.value.sut_key || selected.value.id}.json`;
    await download(`/projects/${selected.value.id}/pack`, name);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
function pickPack() {
  packInput.value?.click();
}
async function importPack(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  let pack: any;
  try {
    pack = JSON.parse(await file.text());
  } catch {
    ElMessage.error("文件不是合法 JSON");
    return;
  }
  try {
    const name = `${pack?.project?.name || file.name.replace(/\.json$/i, "")}（导入）`;
    const result = await api("post", "/projects/import-pack", { pack, name });
    const counts = result.counts || {};
    ElMessage.success(
      `已导入：${counts.pages ?? 0} 个页面、${counts.elements ?? 0} 个元素、${counts.cases ?? 0} 条用例`,
    );
    await refreshProjects();
    const created = projects.value.find((row: any) => row.id === result.project.id);
    if (created) await selectProject(created.id);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

// 项目内角色：owner / editor / viewer。viewer 只读，editor 不能碰环境、成员与定时回归。
const isAdmin = computed(() => session.user?.role === "admin");
const projectRole = computed(() => selected.value?.role || "viewer");
// 界面根据项目身份决定编辑入口，后端仍需独立检查每次写入。项目成员管理还要求所有者身份。
const canWrite = computed(() => !isAdmin.value && ["owner", "editor"].includes(projectRole.value));
const canManage = computed(() => canWrite.value && projectRole.value === "owner");
const canEditCases = canWrite;
const roleLabel = computed(
  () =>
    (({ owner: "所有者", editor: "协作 · 可编辑", viewer: "只读" }) as Record<string, string>)[
      projectRole.value
    ] || "",
);

const memberOpen = ref(false),
  memberBusy = ref(false),
  members = ref<{ owner: any; items: any[] }>({ owner: null, items: [] }),
  memberForm = ref<{ username: string; role: string }>({
    username: "",
    role: "viewer",
  });

// 所有者在这里维护项目协作关系，给项目授权不会改变平台全局角色。
async function openMembers() {
  memberOpen.value = true;
  memberBusy.value = true;
  try {
    members.value = await api("get", `/projects/${selected.value.id}/members`);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    memberBusy.value = false;
  }
}

async function addMember() {
  if (!memberForm.value.username.trim()) return ElMessage.warning("请填成员的平台账号");
  memberBusy.value = true;
  try {
    await api("post", `/projects/${selected.value.id}/members`, {
      username: memberForm.value.username.trim(),
      role: memberForm.value.role,
    });
    memberForm.value.username = "";
    await openMembers();
    ElMessage.success("成员已更新");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    memberBusy.value = false;
  }
}

async function removeMember(row: any) {
  memberBusy.value = true;
  try {
    await api("delete", `/projects/${selected.value.id}/members/${row.user_id}`);
    await openMembers();
    ElMessage.success("成员已移除");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    memberBusy.value = false;
  }
}
// endregion

// region 测试用例 · 用例历史版本与元素批量替换
// 用例版本记录保存前的完整定义，恢复时使用版本编号定位历史内容。
const versionsOpen = ref(false),
  versionBusy = ref(false),
  versionCase = ref<any>(null),
  versions = ref<any[]>([]);

async function openVersions(row: any) {
  versionCase.value = row;
  versionsOpen.value = true;
  await loadVersions();
}

async function loadVersions() {
  versionBusy.value = true;
  try {
    versions.value = (await api("get", `/test-cases/${versionCase.value.id}/versions`)).items;
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    versionBusy.value = false;
  }
}

// 恢复版本会影响当前用例的步骤，历史任务使用的是提交时冻结的副本。
async function restoreVersion(version: any) {
  try {
    await ElMessageBox.confirm(
      `回滚到 ${version.created_at} 的那一版（${version.steps} 步，来源 ${version.reason}）？当前状态会先被存成一版。`,
      "回滚用例",
      { type: "warning" },
    );
  } catch {
    return;
  }
  versionBusy.value = true;
  try {
    await api("post", `/test-cases/${versionCase.value.id}/versions/${version.id}/restore`, {});
    await loadVersions();
    await load();
    ElMessage.success("已回滚到该版本");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    versionBusy.value = false;
  }
}

// 批量把步骤里的元素引用换掉（定位器彻底变了时用）
const bulkOpen = ref(false),
  bulkBusy = ref(false),
  bulk = ref<{ source_element_id: any; target_element_id: any }>({
    source_element_id: null,
    target_element_id: null,
  });

// 元素采集：扫描（无窗口）/ 点选拾取（真窗口）
const scanOpen = ref(false);
// 状态覆盖探测（C29）：只读 GROUP BY，出死状态 / 幽灵状态
const probeOpen = ref(false);

// 界面元素 · 批量替换控件引用
// 替换的是选定范围内步骤的元素编号，已经提交的任务继续使用各自的定位快照。
async function runBulkReplace() {
  if (!bulk.value.source_element_id || !bulk.value.target_element_id)
    return ElMessage.warning("请选择源元素与目标元素");
  bulkBusy.value = true;
  try {
    const result = await api(
      "post",
      `/projects/${selected.value.id}/cases/bulk-replace-element`,
      bulk.value,
    );
    ElMessage.success(
      `已替换 ${result.steps} 处引用，涉及 ${result.cases} 条用例（每条都留了版本）`,
    );
    bulkOpen.value = false;
    bulk.value = { source_element_id: null, target_element_id: null };
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    bulkBusy.value = false;
  }
}
let loadVersion = 0;
const executionEnvironments = ref<{ code: string; status: string }[]>([]);
const executionTarget = ref("");
// endregion

// region 资源加载与项目路由同步
// 切换项目后重新读取用例和关联资源，不能只修改顶部显示的项目名称。
async function load() {
  if (!selected.value) return;

  // 每次进入 load 都分配一个新序号。等待期间如果用户选了其他项目，
  // 旧序号的结果就不再使用。
  const version = ++loadVersion;
  projectLoading.value = true;
  stepResourcesLoading.value = true;
  try {
    // 并行加载当前项目的资源、角色、可用环境和数据集。权限不足的配置项使用本地空值。
    const pid = selected.value.id;
    const [p, c, s, env, prof, roleRows, runners, dataRows] = await Promise.all([
      all(`/projects/${pid}/pages`),
      all(`/test-cases?project_id=${pid}`),
      all(`/projects/${pid}/secrets`),
      canWrite.value || isAdmin.value ? api("get", `/projects/${pid}/environment`) : null,
      api("get", `/projects/${pid}/profile`),
      // 角色只影响登录步骤的可选值：取不到就退回文本框，不能让整个编辑器打不开。
      all(`/projects/${pid}/roles`).catch(() => []),
      canWrite.value ? api("get", `/projects/${pid}/execution-environments`) : [],
      all(`/projects/${pid}/datasets`),
    ]);
    // 请求发出后用户可能切换项目。丢弃上一轮返回的数据，避免出现项目名和用例列表不一致。
    if (version !== loadVersion) return;
    executionEnvironments.value = Array.isArray(runners) ? runners : [];
    datasets.value = dataRows;
    environmentId.value = env?.id;

    // 项目有默认环境时优先显示它。没有默认值才尝试列表第一项，
    // 不能单凭下拉框有值就断定环境空闲。
    executionTarget.value = selected.value.env_code || executionEnvironments.value[0]?.code || "";

    // 从角色记录拿到业务角色标识，去掉空值和重复值，避免登录步骤的下拉框出现重复选项。
    loginRoles.value = Array.from(
      new Set(
        (roleRows || [])
          .map((row: any) => row?.role_key)
          .filter((key: any): key is string => typeof key === "string" && key.length > 0),
      ),
    );
    profile.value = { login_strategy: {}, ...prof };
    paths.value = {
      login_path: prof?.login_strategy?.login_path ?? "/login",
      success_path: prof?.login_strategy?.success_path ?? "/index",
    };
    datasource.value = {
      enabled: false,
      host: "127.0.0.1",
      port: 3306,
      database: "",
      user: "",
      secret_name: "",
      max_rows: 500,
      ...(profile.value.datasource || {}),
    };
    cleanupScope.value = {
      tables: [],
      max_rows: 200,
      ...(profile.value.cleanup || {}),
    };
    pages.value = p;
    cases.value = c;

    // 先用 Set 保存启用用例的编号，再对用户原先选好的列表做过滤。这样既能移除失效项，
    // 又能保留用户指定的执行顺序。
    const enabledIds = new Set(c.filter((item: any) => item.enabled).map((item: any) => item.id));
    const stillEnabled = selectedCases.value.filter((id) => enabledIds.has(id));

    // 只保留刷新后仍启用的用例，协作者停用的用例不能继续作为待提交项。
    if (stillEnabled.length !== selectedCases.value.length) selectedCases.value = stillEnabled;
    secrets.value = s;
    if (env) {
      environment.value = {
        base_url: env.base_url,
        allowed_origins: env.allowed_origins,
        description: env.description,
      };
      originText.value = extraOrigins(env);
    } else {
      environment.value = {
        base_url: "http://127.0.0.1",
        allowed_origins: ["http://127.0.0.1"],
        description: "",
      };
      originText.value = "";
    }
    configurationProjectId.value = pid;

    // 到这里基本信息可以显示，页面元素与状态仍在下一批请求中，
    // 所以配置就绪与步骤资源就绪分开记录。
    projectLoading.value = false;
    // 界面元素 · 按页面加载控件和状态
    // p 是当前项目的页面列表。先取得页面编号，再并行读取各页的子资源供编排器选择。
    const children = await Promise.all(
      p.map(async (page: any) => ({
        elements: await all(`/pages/${page.id}/elements`),
        states: await all(`/pages/${page.id}/states`),
      })),
    );
    if (version !== loadVersion) return;

    // children 每项只包含一个页面的子资源。
    // flatMap 把各页的元素合成一个列表，供编辑器按页面再次筛选。
    elements.value = children.flatMap((x) => x.elements);
    states.value = children.flatMap((x) => x.states);
    stepResourcesReady.value = true;
  } catch (e) {
    if (version === loadVersion) ElMessage.error(errorMessage(e));
  } finally {
    if (version === loadVersion) {
      projectLoading.value = false;
      stepResourcesLoading.value = false;
    }
  }
}
function projectFromQuery() {
  const id = positiveId(route.query.project);
  return projects.value.find((project) => project.id === id) ?? projects.value[0];
}
// 离开旧项目之前先检查编辑器，用户选择继续编辑时应留在当前项目。
async function selectProject(id: number) {
  const project = projects.value.find((item) => item.id === id);
  if (!project || !(await closeSteps())) return;
  const loading = choose(project);
  await router.replace({ query: { ...route.query, project: String(id) } });
  await loading;
}
watch(
  () => route.query.project,
  () => {
    const project = projectFromQuery();
    if (project && project.id !== selected.value?.id) void choose(project);
  },
);
watch(
  () => route.query.tab,
  (value) => {
    const stage = stageFromQuery(value);
    if (stage === tab.value) return;
    tab.value = stage;
    stepCase.value = null;
    stepOrigin.value = "cases";
  },
);
onBeforeRouteUpdate((to, from) => {
  if (to.query.project !== from.query.project || to.query.tab !== from.query.tab)
    return canDiscardSteps();
});
onBeforeRouteLeave(canDiscardSteps);
onMounted(async () => {
  try {
    await refreshProjects();
    const project = projectFromQuery();
    if (project) await choose(project);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
});
// endregion

// region 界面元素 · 预置资源与页面元素表单
const menuRows = ref<{role:string;name:string}[]>([]);
// 仅向空项目导入静态页面和控件，不访问被测网站。已有资源通过扫描或编辑维护。
async function installCatalog(){
  const id = selected.value.id;
  try {
    await ElMessageBox.confirm("将添加设备资产系统的页面、菜单和控件，并补充空白登录策略。账号、环境和用例需单独配置。","导入页面配置");
    if(id!==selected.value?.id) return;
    const result = await api("post", `/projects/${id}/asset-catalog`, {});
    if(id===selected.value?.id) await load();
    ElMessage.success(`已导入 ${result.pages} 个页面`);
  } catch(e){ if(e!=="cancel" && e!=="close") ElMessage.error(errorMessage(e)); }
}
// 新建时初始化空白项目，编辑时回填当前资料。保存前的修改只保留在表单内。
function open(type: string, row?: any) {
  kind.value = type;
  editing.value = row || null;
  // 每次开弹窗先清掉「从执行页新建」的意图，否则上一轮取消后残留的标志会让
  // 之后任何一次用例创建都去动已选用例。
  caseFromRun.value = false;
  const defaults: any = {
    project: { name: "", description: "", env_code: "", enabled: true },
    page: { menu_labels:{}, name: "", page_key: null, purpose: "", path: "/", enabled: true },
    // 界面元素 · 初始化控件表单
    // page_id 指定所属页面，定位方式和定位值描述目标，allowed_actions 供步骤编辑时判断可用操作。
    element: {
      business: {},
      element_key: null,
      name: "",
      purpose: "",
      page_id: pages.value[0]?.id,
      control_type: "input",
      locator_type: "css",
      locator_value: "",
      allowed_actions: ["INPUT", "CLICK", "WAIT", "ASSERT"],
      input_constraints: {},
      sensitive: false,
      required: false,
      enabled: true,
    },
    state: {
      name: "",
      code: "",
      purpose: "",
      page_id: pages.value[0]?.id,
      rule: {
        match: "all",
        conditions: [{ type: "url_contains", value: "/" }],
      },
      enabled: true,
    },
    // 测试用例 · 初始化用例基本信息
    // 用例先关联项目，保存得到编号后再打开 StepEditor 编排步骤。
    case: {
      name: "",
      description: "",
      enabled: true,
      project_id: selected.value?.id,
      // 这三项已经不在弹窗里（弹窗只剩名称 / 说明 / 启用），但**不能从提交数据里拿掉**：
      // `PATCH /test-cases/{id}` 走 CaseInput，缺省字段会被填回默认值——requires 清空、
      // mutates 打回 false、场景快照抹掉，不报错，下一次提交任务才炸。
      // 新建沿用这套默认值；编辑时由 save() 用原行覆盖。
      requires: [],
      mutates: false,
      snapshot_code: null,
      dataset_id: null,
    },
    secret: { name: "", value: "", enabled: true },
  };
  form.value = row
    ? Object.fromEntries(Object.keys(defaults[type]).map((k) => [k, clone(row[k])]))
    : defaults[type];
  if(type==="page") menuRows.value = Object.entries(form.value.menu_labels||{}).map(([role,name])=>({role,name:String(name)}));
  if(type==="element") form.value.business={region:"",columns:[],choices:[],checkbox:false,remote:false,...form.value.business};
  modal.value = true;
}
function controlChanged(value: string) {
  form.value.allowed_actions = [
    "WAIT",
    "ASSERT",
    ...(["input", "textarea"].includes(value)
      ? ["INPUT", "CLICK"]
      : ["native_select", "element_select"].includes(value)
        ? ["SELECT", "CLICK"]
        : ["CLICK"]),
  ];
}
function conditionType(cond: any, type: string) {
  Object.keys(cond).forEach((k) => delete cond[k]);
  cond.type = type;
  if (type.startsWith("url_")) cond.value = "";
  else {
    cond.element_id = null;
    if (type.startsWith("text_")) cond.expected_text = "";
  }
}
// endregion

// region 测试用例 · 步骤编辑器的打开与关闭
function openSteps(row: any) {
  // 用例列表进来的：返回还是用例列表
  stepOrigin.value = "cases";
  stepCase.value = row;
}
// 从执行页跳去编排时保留返回路径，保存后可以继续完成原来的任务选择。
function openStepsFromRun(row: any) {
  // 执行页进来的：tab 不动（就停在执行页），返回时直接把编辑器撤掉，选择自然还在
  stepOrigin.value = "run";
  stepCase.value = row;
}
let confirmingDiscard = false;
// 返回、切换页签和切换项目共享这道检查。未保存时要让用户决定是否放弃。
async function canDiscardSteps() {
  // 生成器预览与正式步骤编辑器各有自己的未保存状态，离开前要先询问当前显示的编辑器。
  if (generating.value && generator.value) {
    if (!(await generator.value.canDiscard())) return false;
    generating.value = false;
  }
  if (!stepEditor.value?.dirty) return true;

  // 确认框还未关闭时拦住重复触发，防止返回和切换页签同时弹出两次提示。
  if (confirmingDiscard) return false;
  confirmingDiscard = true;
  try {
    await ElMessageBox.confirm("步骤有未保存的修改，确定放弃并离开吗？", "未保存的步骤", {
      type: "warning",
      confirmButtonText: "放弃修改",
      cancelButtonText: "继续编辑",
    });
    return true;
  } catch {
    return false;
  } finally {
    confirmingDiscard = false;
  }
}
async function closeSteps() {
  if (stepCase.value && !(await canDiscardSteps())) return false;
  stepCase.value = null;
  stepOrigin.value = "cases";
  return true;
}
// 保存后的启用步骤数量决定执行页能否解除待编排提示。
function updateEnabledStepCount(caseId: number, enabledCount: number) {
  const row = cases.value.find((item) => item.id === caseId);
  if (row) row.enabled_step_count = enabledCount;
}
function createCaseFromRun() {
  open("case");
  caseFromRun.value = true;
}
// endregion

// region 项目与测试资源的保存和停用
// 页面与元素管理共用资源表单。新增页面需要项目编号，新增元素需要所属页面编号，用例步骤由 StepEditor 单独保存。
async function save() {
  // 从执行页新建用例时，保存成功需要把新编号追加到原来的执行顺序。
  // 正常用例列表新增无需这个动作。
  // 保存过程中弹窗会关闭、load() 会跑，标志位要在这之前取下来：
  // 它决定保存成功后是"留在执行页并追加到已选末尾"还是普通刷新。
  const appendCreatedCase = kind.value === "case" && !editing.value && caseFromRun.value;
  // 用例落在哪个项目，必须在发请求前定下来：响应回来和列表刷新之间可能已经切过一次项目，
  // 那时候再看 selected 就只剩 B，比较不出"A 的新用例不该进 B 的已选"。
  const originProjectId = appendCreatedCase
    ? ((form.value as any).project_id ?? selected.value?.id)
    : null;
  // 管理员不能改用例：按钮已经藏了，这里再兜一次，防止深链或旧标签页把表单送出去。
  if (kind.value === "case" && !canEditCases.value) {
    ElMessage.warning("管理员不能编辑用例，用例由测试人员维护");
    return;
  }
  busy.value = true;
  try {
    // 编辑记录需要已有编号，新建记录需要所属项目或页面。先确定请求路径和方法，
    // 再统一提交表单副本。
    let path = "",
      method = editing.value ? "patch" : "post";
    const data = clone(form.value);
    if (kind.value==="page") {
      data.menu_labels=Object.fromEntries(menuRows.value.map(r=>[r.role.trim(),r.name.trim()]));
      if(Object.keys(data.menu_labels).length!==menuRows.value.length) throw new Error("每个角色只能设置一个菜单名称");
    }
    if (kind.value === "page" && !data.page_key) delete data.page_key;
    if (kind.value === "element" && !data.element_key) delete data.element_key;
    // 测试项目管理按请求方法区分新建和编辑。更新时把项目编号放入路径，新建时由服务端指定所有者。
    if (kind.value === "project")
      path = editing.value ? `/projects/${editing.value.id}` : "/projects";
    // 界面元素 · 选择页面和控件的保存接口
    // 新建页面归属项目，新建元素归属页面。编辑已有资源时按自身编号定位。
    if (kind.value === "page")
      path = editing.value ? `/pages/${editing.value.id}` : `/projects/${selected.value.id}/pages`;
    if (["element", "state"].includes(kind.value)) {
      const pageId = data.page_id;
      // 新建时父页面编号已放在路由中，提交给元素或状态模型的字段不再包含 page_id。
      delete data.page_id;
      path = editing.value
        ? `/${kind.value === "element" ? "elements" : "states"}/${editing.value.id}`
        : `/pages/${pageId}/${kind.value === "element" ? "elements" : "states"}`;
    }
    // 测试用例 · 选择用例保存接口
    // 这里只保存用例属性。步骤列表由 StepEditor.saveCaseSteps 按保存后的用例编号提交。
    if (kind.value === "case")
      path = editing.value ? `/test-cases/${editing.value.id}` : "/test-cases";
    if (kind.value === "secret") {
      path = `/projects/${selected.value.id}/secrets`;
      method = "post";
    }

    // 编辑框没有覆盖用例的所有属性，保留原来已经存在的配置，避免仅修改名称时丢失其他设置。
    // 弹窗只改名称 / 说明 / 启用，但 PATCH 是整体替换：省略的字段会被 CaseInput 的默认值
    // 盖掉。所以编辑时按原行把这四项原样带回，用户动没动它们都不影响。
    if (kind.value === "case" && editing.value) {
      for (const key of ["requires", "mutates", "snapshot_code", "dataset_id"]) {
        if (editing.value[key] !== undefined) data[key] = clone(editing.value[key]);
      }
    }
    const row = await api(method, path, data);
    modal.value = false;
    if (kind.value === "secret") form.value.value = "";
    ElMessage.success("已保存");
    if (kind.value === "project") {
      await refreshProjects();
      await selectProject(row.id);
    } else if (appendCreatedCase) {
      // 执行页内联新建：停在执行页，不碰 tab、不碰视口。已选顺序由 load() 原样保留
      // （它只按"仍启用"过滤），新用例启用才排到末尾；未启用就只落在当前项目里。
      caseFromRun.value = false;

      // 再次检查项目编号，避免慢请求把刚创建的用例添加到用户后来切换到的项目。
      // 响应回来时已经不在原项目：用例留在它自己的项目里，不碰当前项目的已选，
      // 也不再拿 A 的列表去刷 B 的界面。
      if (selected.value?.id === originProjectId) {
        await load();
        // 刷新期间也可能被切走，所以刷新完再核对一次，而不是只看请求刚回来的那一眼。
        if (selected.value?.id === originProjectId && row.enabled)
          selectedCases.value = [...selectedCases.value, row.id];
      }
    } else await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
// 停用后刷新项目列表，历史任务与结果仍保留。
async function disable(type: string, row: any) {
  try {
    if (type === "project" && !(await canDiscardSteps())) return;
    await ElMessageBox.confirm(
      `停用“${row.name}”？历史执行记录会保留，当前引用可能阻止此操作。`,
      "停用确认",
      { type: "warning" },
    );
    const resource = {
      project: "projects",
      page: "pages",
      element: "elements",
      state: "states",
      case: "test-cases",
      secret: "secrets",
      dataset: "datasets",
    }[type];
    await api("delete", `/${resource}/${row.id}`);
    if (type === "project") {
      stepCase.value = null;
      await refreshSelection();
    } else await load();
    ElMessage.success("已停用");
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(errorMessage(e));
  }
}
// endregion

// region 环境配置、项目适配与数据清理
// 测试项目管理在此保存访问地址和允许来源。实际运行使用的隔离环境由提交任务时的选择决定。
async function saveEnvironment() {
  if (!canManage.value || !configurationReady.value || projectLoading.value) return;
  try {
    if (!baseOrigin.value) return ElMessage.warning("请填写完整的访问地址");
    const origins = new Set([baseOrigin.value]);
    for (const line of originText.value.split("\n")) {
      const value = line.trim();
      if (!value) continue;
      const site = siteOrigin(value);
      if (!site || !/^https?:\/\/[^/?#\\]+\/?$/i.test(value))
        return ElMessage.warning("额外来源仅填写协议、主机和端口，每行一个");
      origins.add(site);
    }
    const saved = await api("put", `/projects/${selected.value.id}/environment`, {
      ...environment.value, base_url: environment.value.base_url.trim(), allowed_origins: [...origins],
    });
    if (selected.value?.id === saved.project_id) {
      environmentId.value = saved.id;
      originText.value = extraOrigins(saved);
    }
    ElMessage.success("默认环境已保存");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
/** 保存项目级配置块。
 *
 * profile 的 PUT 是**整体替换**，所以必须把没在界面上编辑的字段原样带回去——
 * 只发 datasource 会把登录策略、不变量一起清空，而这种错不会报错，只会在下一次
 * 提交任务时才炸。
 */
async function saveProjectProfile() {
  if (!canManage.value || !configurationReady.value || projectLoading.value) return;
  const projectId = selected.value.id;
  const base = profile.value || {};
  try {
    const payload = {
      variant_code: base.variant_code || "DEFAULT",
      org_depth: base.org_depth || 2,
      login_strategy: base.login_strategy || {},
      locator_strategy: base.locator_strategy || [],
      capabilities: base.capabilities || [],
      variables: base.variables || {},
      invariants: base.invariants || [],
      datasource: { ...datasource.value },
      cleanup: { ...cleanupScope.value },
    };
    const updated = await api("put", `/projects/${projectId}/profile`, payload);
    if (configurationProjectId.value !== projectId) return;
    profile.value = updated;
    ElMessage.success("已保存项目配置");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}

/** 清理只报数（dry-run）或真删。默认 dry-run：删数据是唯一不可逆的动作。 */
async function runCleanup(dryRun: boolean) {
  if (!canManage.value || !configurationReady.value || projectLoading.value) return;
  const projectId = selected.value.id;
  const rules = cleanupRules.value.filter((rule) => rule.table && rule.where);
  if (!rules.length) return ElMessage.warning("至少填一条表名与条件");
  if (!dryRun) {
    try {
      await ElMessageBox.confirm(
        `将真正删除 ${rules.map((r) => r.table).join("、")} 中满足条件的数据，不可撤销。`,
        "确认清理",
        { type: "warning", confirmButtonText: "确认删除", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
  }
  if (configurationProjectId.value !== projectId) return;
  try {
    const result = await api("post", `/projects/${projectId}/cleanup`, { rules, dry_run: dryRun });
    if (configurationProjectId.value !== projectId) return;
    cleanupResult.value = result;
    ElMessage.success(dryRun ? "已统计命中行数（未删除）" : "已清理");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
// endregion

// region 执行任务 · 创建执行任务、查看结果与复制用例
const creationKey = ref("");
// 视口矩阵：默认只跑一个，选了多个才会把用例展开成多条 TaskCase。
const VIEWPORT_PRESETS = ["1920x1080", "1440x900", "1024x768", "768x1024", "390x844"];
const selectedViewports = ref<string[]>(["1440x900"]);

// 用例、视口或目标环境改变后，下一次提交代表不同的执行意图，必须重新生成防重复编号。
watch([selectedCases, selectedViewports, executionTarget], () => {
  creationKey.value = "";
});
// 执行任务 · 从工作台启动测试
// 提交测试任务分两次请求。先按选中的一个或多个用例创建草稿，再提交任务编号，入队成功后打开详情页。
async function createTask() {
  if (!canWrite.value) return;
  if (!selectedCases.value.length) return ElMessage.warning("请选择至少一个启用用例");
  if (hasUnreadyCases.value)
    return ElMessage.warning("请先点击「编排步骤」，保存至少一个启用步骤。");
  if (!selectedViewports.value.length) return ElMessage.warning("请至少选择一个视口");
  busy.value = true;
  // 创建请求可能因网络问题重试。复用同一个幂等键，服务端才能识别这是同一次创建意图。
  if (!creationKey.value) creationKey.value = crypto.randomUUID();
  try {
    // 第一次请求只建立任务记录。case_ids 保留用例顺序，
    // viewports 表示浏览器窗口尺寸，环境代码指定运行目标。
    const task = await api(
      "post",
      "/tasks",
      {
        project_id: selected.value.id,
        case_ids: selectedCases.value,
        ...(executionTarget.value ? { environment_code: executionTarget.value } : {}),
        viewports: selectedViewports.value,
        // 工作台新入口固定要求：必须跑在受管环境上，结束后恢复默认数据。
        // 没有开关——这条路径没有「沿用上一状态」的合法场景。
        restore_after_task: true,
      },
      { "Idempotency-Key": creationKey.value },
    );

    // 创建成功已经拿到任务编号，创建请求的防重复键到此结束。接下来把这个编号交给提交接口。
    creationKey.value = "";
    // 到这里已经拿到任务编号。提交时后端才展开运行计划并冻结步骤，成功后跳到详情页。
    await api("post", `/tasks/${task.id}/submit`, {});
    showResult(task.id);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
// 结果查看 · 打开任务详情
// 详情页按任务编号查询报告，运行中也能查看已写入的步骤和日志。
function showResult(id: number) {
  void router.push({
    name: "task-detail",
    params: { taskId: id },
    query: { from: "workspace", project: selected.value?.id, advanced: route.query.advanced },
  });
}
async function diagnosticSubmitted(id: number) {
  diagnosticElement.value = null;
  showResult(id);
}
// 测试用例 · 复制已有用例
// 新用例有自己的编号和步骤，后续编辑各自保存。
async function copyCase(row: any) {
  try {
    const { value } = await ElMessageBox.prompt(
      "输入独立副本名称；复制全部步骤，执行结果保留在原任务。",
      "复制用例",
      {
        inputValue: `${row.name} 副本`,
        inputValidator: (value: string) =>
          (!!value?.trim() && value.length <= 120) || "请填写1–120字名称",
      },
    );
    const duplicate = await api("post", `/test-cases/${row.id}/copy`, {
      name: value,
    });
    await load();
    stepCase.value = duplicate;
    ElMessage.success("已创建独立副本");
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(errorMessage(e));
  }
}
// endregion
</script>
<template>
  <div class="page-heading">
    <div>
      <h1>{{ isAdmin ? "项目查阅" : "测试工作台" }}<span class="title-dot">.</span></h1>
      <p>{{ isAdmin ? "查看项目用例、任务记录和执行证据。" : "配置用例、提交执行并查看结果。" }}</p>
    </div>
    <div class="heading-actions">
      <input
        v-if="showSecondaryProjectTools && !isAdmin"
        ref="packInput"
        type="file"
        accept="application/json,.json"
        style="display: none"
        @change="importPack"
      />
      <el-button v-if="showSecondaryProjectTools && !isAdmin" text @click="pickPack">导入域包</el-button>
      <el-button v-if="!isAdmin" @click="loadInactiveProjects">停用与归档项目</el-button>
      <!-- 新建与编辑共用项目表单，新建入口不携带旧记录。 -->
      <el-button v-if="!isAdmin" type="primary" @click="open('project')">＋ 新建项目</el-button>
    </div>
  </div>
  <el-dialog v-model="projectHistory" title="停用与归档项目" width="min(760px,95vw)">
    <p class="muted">仅显示你拥有的项目。恢复归档后仍为停用状态，启用后将重新出现在项目列表。</p>
    <el-table :data="inactiveProjects" empty-text="暂无停用或归档的项目">
      <el-table-column prop="name" label="项目" />
      <el-table-column label="状态" width="100"><template #default="{ row }">{{ row.archived_at ? "已归档" : "已停用" }}</template></el-table-column>
      <el-table-column label="操作" width="235"><template #default="{ row }">
        <el-button v-if="row.archived_at" text @click="manage('project',row,'restore')">恢复</el-button>
        <template v-else>
          <el-button text type="primary" @click="manage('project',row,'enable')">启用</el-button>
          <el-button text @click="manage('project',row,'archive')">归档</el-button>
        </template>
        <el-button text type="danger" @click="manage('project',row,'purge')">永久删除</el-button>
      </template></el-table-column>
    </el-table>
  </el-dialog>
  <section class="work-content workbench" v-loading="projectLoading">
    <template v-if="selected">
      <div class="workspace-context">
        <div class="project-switcher">
          <label for="current-project">项目</label>
          <el-select
            id="current-project"
            :model-value="selected.id"
            filterable
            placeholder="选择项目"
            @change="selectProject"
          >
            <el-option-group v-for="group in projectGroups" :key="group.key" :label="group.label">
              <el-option
                v-for="project in group.items"
                :key="project.id"
                :value="project.id"
                :label="projectLabel(project)"
              />
            </el-option-group>
          </el-select>
          <el-tag size="small" effect="plain">{{ roleLabel }}</el-tag>
        </div>
        <div class="workspace-actions">
          <el-button v-if="showSecondaryProjectTools" text @click="exportPack">导出域包</el-button>
          <el-button v-if="canManage" text @click="openMembers">成员</el-button>
          <el-dropdown
            v-if="canManage"
            trigger="click"
            @command="projectCommand"
          >
            <el-button>项目设置</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="edit">编辑项目</el-dropdown-item>
                <el-dropdown-item v-if="selected.enabled" command="disable" divided>停用项目</el-dropdown-item>
                <el-dropdown-item command="archive">归档项目</el-dropdown-item>
                <el-dropdown-item command="purge" divided>永久删除空项目</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </div>
        <nav v-if="!legacyNav" class="stage-nav workspace-nav" aria-label="项目工作区">
          <button
            v-for="stage in MAIN_STAGES"
            :key="stage.name"
            type="button"
            class="stage-pill"
            :class="{ active: tab === stage.name }"
            :aria-current="tab === stage.name ? 'page' : undefined"
            @click="goto(stage.name)"
          >{{ stage.label }}</button>
          <span class="stage-spacer" />
          <el-button @click="openResource()">资源库</el-button>
          <el-dropdown v-if="showSecondaryProjectTools" trigger="click" @command="goto">
            <el-button text>策略</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item
                  v-for="item in POLICY_TABS.filter((entry) => !entry.manage || canManage)"
                  :key="item.name"
                  :command="item.name"
                >{{ item.label }}</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </nav>
        <el-tabs v-if="legacyNav" v-model="tab" :before-leave="closeSteps"
          ><el-tab-pane label="页面" name="pages" /><el-tab-pane
            label="元素"
            name="elements" /><el-tab-pane
            label="页面状态"
            name="states" /><el-tab-pane
            label="测试用例"
            name="cases" /><el-tab-pane
            label="准备模板"
            name="templates" /><el-tab-pane
            label="执行任务"
            name="tasks" /><el-tab-pane
            label="质量看板"
            name="dashboard" /><el-tab-pane
            label="缺陷"
            name="defects" /><el-tab-pane
            v-if="showSecondaryProjectTools && canManage"
            label="定时回归"
            name="schedules" /><el-tab-pane
            v-if="showSecondaryProjectTools && canManage"
            label="接口越权"
            name="authz" /><el-tab-pane
            label="需求覆盖"
            name="requirements" /><el-tab-pane
            label="视觉基线"
            name="visual" /><el-tab-pane
            label="环境与凭据"
            name="environment" /></el-tabs
        ><template v-if="tab === 'dashboard'"
          ><ProjectDashboard :project-id="selected.id" /></template
        ><template v-if="tab === 'defects'"
          ><DefectList :project-id="selected.id" :readonly="!canWrite" /></template
        ><template v-if="showSecondaryProjectTools && canManage && tab === 'schedules'"
          ><ScheduleList :project-id="selected.id" :cases="cases" /></template
        ><template v-if="showSecondaryProjectTools && tab === 'authz'"
          ><AuthzPanel
              :project-id="selected.id"
              :can-write="canWrite"
            /></template
        ><template v-if="tab === 'requirements'"
          ><RequirementMatrix
            :project-id="selected.id"
            :can-edit="canEditCases"
          /></template
        ><template v-if="tab === 'visual'"
          ><VisualReview :project-id="selected.id" :readonly="!canWrite" /></template
        ><template v-if="stepCase"
          ><div class="section-toolbar">
            <h3>{{ stepCase.name }} · 步骤编排</h3>
            <el-button @click="closeSteps">{{
              stepOrigin === "run" ? "返回执行" : "返回用例"
            }}</el-button>
          </div>
            <el-alert
              v-if="!canEditCases"
              type="info"
              :closable="false"
              show-icon
              :title="
                isAdmin
                  ? '管理员只读：用例配置与执行由测试人员负责'
                  : '只读成员：可以查看步骤与结果，不能编辑'
              "
            />
            <StepEditor
              v-if="stepResourcesReady"
              ref="stepEditor"
              :key="stepCase.id"
              :case-id="stepCase.id"
              :readonly="!canEditCases || !!stepCase.archived_at"
              :project-id="selected.id"
              :elements="elements"
              :states="states"
              :secrets="secrets"
              :pages="pages"
              :roles="loginRoles"
              :can-open-library="canEditCases"
              @library="openResource('elements')"
              @steps-saved="updateEnabledStepCount"
            />
            <el-skeleton v-else-if="stepResourcesLoading" :rows="4" animated />
            <el-alert v-else type="error" :closable="false" title="步骤所需的页面与元素加载失败">
              <el-button size="small" @click="load">重新加载</el-button>
            </el-alert>
        </template
        ><template v-if="!stepCase && tab === 'cases'"
          ><AssetTable
            kind="case"
            :rows="matchingCases"
            :can-write="canEditCases"
            :can-manage="canManage"
            @manage="(row,action) => manage('case',row,action)"
            :latest-case-results="latestCaseResults"
            @open-result="showResult"
            @create="open('case')"
            @edit="open('case', $event)"
            @disable="disable('case', $event)"
            @copy="copyCase"
            @versions="openVersions"
            @step="openSteps($event)"
          >
            <template #filters>
              <div class="case-filters">
                <el-input v-model="caseQuery" placeholder="搜索用例名称" aria-label="搜索用例名称" clearable />
                <el-select v-model="caseState" aria-label="筛选用例状态" placeholder="全部状态">
                  <el-option label="未归档" value="" />
                  <el-option label="已归档" value="archived" />
                  <el-option label="已启用" value="enabled" />
                  <el-option label="已停用" value="disabled" />
                </el-select>
              </div>
              <el-button
                v-if="canEditCases"
                type="primary"
                plain
                :disabled="!stepResourcesReady"
                @click="generating = true"
              >自动生成用例</el-button>
            </template>
          </AssetTable>
          <CaseGenerator v-if="generating && selected && canEditCases" ref="generator" :key="selected.id"
            :project-id="selected.id" :login-page="profile?.login_strategy?.page" :login-path="profile?.login_strategy?.login_path" :roles="loginRoles" :pages="pages" :elements="elements"
            :states="states" :secrets="secrets" @close="generating = false" @saved="generatedCase" />
        </template
        ><template v-if="!stepCase && tab === 'tasks'"
          ><div v-if="canWrite" class="run-box">
            <div>
              <h3>创建执行任务</h3>
              <p class="muted">
                按选择顺序串行执行，同时选中的依赖用例优先。提交时冻结当前配置。
              </p>
              <p class="muted">任务结束后自动恢复测试数据</p>
              <el-select
                v-if="executionEnvironments.length"
                v-model="executionTarget"
                class="execution-target"
                aria-label="执行环境"
                style="max-width:300px"
              >
                <el-option
                  v-for="env in executionEnvironments"
                  :key="env.code"
                  :label="env.code"
                  :value="env.code"
                  :disabled="env.status==='BROKEN'"
                />
              </el-select>
            </div>
            <el-select
              v-model="selectedCases"
              multiple
              filterable
              placeholder="依次选择启用用例"
              ><el-option
                v-for="item in cases.filter((c) => c.enabled)"
                :key="item.id"
                :label="item.name"
                :value="item.id" /></el-select
            ><el-button @click="createCaseFromRun">＋ 新建用例</el-button
            ><el-select
              v-model="selectedViewports"
              multiple
              placeholder="视口"
              class="viewport-select"
              ><el-option
                v-for="item in VIEWPORT_PRESETS"
                :key="item"
                :label="item"
                :value="item" /></el-select
            ><el-button
              type="primary"
              :loading="busy"
              :disabled="!selectedCases.length || hasUnreadyCases"
              @click="createTask"
              >提交执行 →</el-button
            >
            <ol v-if="selectedCaseItems.length" class="selected-case-order" aria-label="用例选择顺序">
              <li v-for="item in selectedCaseItems" :key="item.id">
                <span class="case-name">{{ item.name }}</span
                ><el-tag v-if="!item.enabled_step_count" type="warning" size="small">待编排</el-tag
                ><el-button
                  v-if="canEditCases"
                  text
                  type="primary"
                  size="small"
                  @click="openStepsFromRun(item)"
                  >编排步骤</el-button
                >
              </li>
            </ol>
            <el-alert
              v-if="hasUnreadyCases"
              class="run-readiness"
              type="warning"
              :closable="false"
              show-icon
              title="请先点击「编排步骤」，保存至少一个启用步骤。"
            />
          </div>
          <section class="workspace-task-history" aria-label="项目任务记录">
            <h3>任务记录</h3>
            <TaskHistory :key="selected.id" :project-id="selected.id" :can-execute="canWrite" />
          </section>
        </template
        ><template v-if="tab === 'environment' && configurationReady"
          >
          <div class="stage-subnav">
            <button :class="{ active: envTab === 'env' }" @click="envTab = 'env'">环境</button>
            <button :class="{ active: envTab === 'data' }" @click="envTab = 'data'">
              {{ advancedMode ? "数据源与清理" : "数据源" }}
            </button>
            <button :class="{ active: envTab === 'secrets' }" @click="envTab = 'secrets'">凭据</button>
          </div>
          <template v-if="envTab === 'env'"
            ><div class="settings-block">
            <h3>默认访问环境</h3>
            <el-form label-position="top"
              ><el-form-item label="访问地址"
                ><el-input
                  v-model="environment.base_url"
                  :disabled="!canManage"
                  placeholder="http://127.0.0.1" /></el-form-item
              ><p class="muted">默认允许来源　{{ baseOrigin || "填写访问地址后自动生成" }}</p>
              <details :open="Boolean(originText)" class="extra-origins">
                <summary>额外允许来源（可选）</summary>
                <el-input v-model="originText" :disabled="!canManage" type="textarea" :rows="2"
                  placeholder="仅跨站访问时填写，每行一个来源，例如 http://127.0.0.1:18095" />
              </details>
              <el-form-item label="说明"
                ><el-input
                  v-model="environment.description"
                  :disabled="!canManage" /></el-form-item
              ><el-button
                v-if="canManage"
                type="primary"
                @click="saveEnvironment"
                >保存环境</el-button
              ><span v-else class="muted"
                >环境与允许来源属于项目网络边界，只有所有者能改。</span
              ><el-button v-if="canManage && environmentId" type="danger" plain
                @click="manage('environment',{id:environmentId},'purge')">删除默认环境配置</el-button></el-form
            >
          </div>
          </template>
          <template v-if="envTab === 'data'">
          <div class="settings-block">
            <h3>被测数据库（只读）</h3>
            <p class="muted">
              <code>ASSERT_DB</code> 与 <code>PICK_DATA</code> 用它。界面说"操作成功"不等于数据对，
              库断言看的就是这一步。密码不在这里：先去「安全凭据」建一条，这里只填引用名。
            </p>
            <el-form label-position="top">
              <el-form-item label="启用">
                <el-switch v-model="datasource.enabled" :disabled="!canManage" />
              </el-form-item>
              <div class="inline-grid">
                <el-form-item label="主机">
                  <el-input v-model="datasource.host" :disabled="!canManage" />
                </el-form-item>
                <el-form-item label="端口">
                  <el-input-number v-model="datasource.port" :min="1" :max="65535" :disabled="!canManage" />
                </el-form-item>
                <el-form-item label="库名">
                  <el-input v-model="datasource.database" :disabled="!canManage" />
                </el-form-item>
                <el-form-item label="账号">
                  <el-input v-model="datasource.user" :disabled="!canManage" />
                </el-form-item>
                <el-form-item label="密码凭据引用名">
                  <el-input v-model="datasource.secret_name" :disabled="!canManage" />
                </el-form-item>
                <el-form-item label="查询行数上限">
                  <el-input-number v-model="datasource.max_rows" :min="1" :max="5000" :disabled="!canManage" />
                </el-form-item>
              </div>
            </el-form>
          </div>
          <div v-if="advancedMode" class="settings-block">
            <h3>清理范围（可按谓词删表）</h3>
            <p class="muted">
              只列这个项目**允许清理哪些表**。真正的删除条件还必须锚定一个可判定标识
              （例如 <code>asset_code like 'PH2_%'</code>）：<code>1=1</code> 与
              <code>like '%'</code> 会被直接拒绝——那不是清理，是清空。
            </p>
            <el-form label-position="top">
              <el-form-item label="允许清理的表（逗号分隔）">
                <el-input
                  :model-value="(cleanupScope.tables || []).join(', ')"
                  :disabled="!canManage"
                  placeholder="asset_device, asset_loan"
                  @update:model-value="
                    (value: string) =>
                      (cleanupScope.tables = value.split(',').map((x) => x.trim()).filter(Boolean))
                  "
                />
              </el-form-item>
              <el-form-item label="单次行数上限">
                <el-input-number
                  v-model="cleanupScope.max_rows"
                  :min="1"
                  :max="5000"
                  :disabled="!canManage"
                 />
              </el-form-item>
              <el-button v-if="canManage" type="primary" @click="saveProjectProfile">
                {{ advancedMode ? "保存数据源与清理范围" : "保存数据源" }}
              </el-button>
            </el-form>
          </div>
          <div v-if="advancedMode" class="settings-block">
            <h3>执行清理</h3>
            <p class="muted">
              先「只统计」看命中多少行，确认无误再「真删」。超过行数上限时一条都不删——
              删一半的数据比不删更难判断。
            </p>
            <div v-for="(rule, index) in cleanupRules" :key="index" class="section-toolbar">
              <el-input v-model="rule.table" placeholder="表名" style="width: 200px" />
              <el-input v-model="rule.where" placeholder="asset_code like 'PH2_%'" style="width: 340px" />
              <el-button text @click="cleanupRules.splice(index, 1)">移除</el-button>
            </div>
            <el-button text @click="cleanupRules.push({ table: '', where: '' })">＋ 添加规则</el-button>
            <div class="section-toolbar">
              <el-button :disabled="!canManage" @click="runCleanup(true)">只统计</el-button>
              <el-button type="danger" :disabled="!canManage" @click="runCleanup(false)">真删</el-button>
            </div>
            <template v-if="cleanupResult">
              <el-alert
                :closable="false"
                :type="cleanupResult.dry_run ? 'info' : 'warning'"
                :title="`${cleanupResult.dry_run ? '只统计（未删除）' : '已执行删除'} · 允许的表：${(cleanupResult.allowed_tables || []).join('、') || '无'}`"
              />
              <el-table :data="cleanupResult.results" size="small">
                <el-table-column prop="table" label="表" width="200" />
                <el-table-column prop="where" label="条件" min-width="240" />
                <el-table-column prop="matched" label="命中" width="90" />
                <el-table-column prop="deleted" label="已删" width="90" />
              </el-table>
            </template>
          </div>
          </template>
          <template v-if="envTab === 'secrets'">
          <template v-if="canManage">
            <h3>网页登录</h3>
            <p class="muted">RuoYi 自动识别账号框、密码框和登录按钮。登录路径由本项目所有角色共用。</p>
            <el-form label-width="120px">
              <el-form-item label="环境地址">{{ environmentId ? baseOrigin : "请先在「环境」中保存访问地址" }}</el-form-item>
              <el-form-item label="登录路径">
                <el-input v-model="paths.login_path" placeholder="/login" />
              </el-form-item>
              <el-form-item label="登录成功路径">
                <el-input v-model="paths.success_path" placeholder="/index" />
              </el-form-item>
              <el-form-item v-if="legacyLogin">
                <span class="muted">当前沿用旧版登录元素。保存后，所有角色改用上方路径验证登录。</span>
              </el-form-item>
              <el-form-item v-if="loginRoles.length">
                <span>已绑定角色　{{ loginRoles.join("、") }}</span>
                <el-button v-if="pathsChanged" type="primary" link :loading="busy" @click="updatePaths">仅更新登录路径</el-button>
              </el-form-item>
              <el-form-item label="角色标识"><el-input v-model="account.role_key" placeholder="如 student，每个角色只需绑定一次" /></el-form-item>
              <el-form-item label="被测账号"><el-input v-model="account.username" autocomplete="off" /></el-form-item>
              <el-form-item label="被测密码"><el-input v-model="account.password" type="password" autocomplete="new-password" /></el-form-item>
              <el-form-item><el-button :loading="busy" @click="bindAccount">保存并绑定角色</el-button></el-form-item>
            </el-form>
          </template>
          <div class="section-toolbar">
            <div>
              <h3>安全凭据</h3>
              <p class="muted">
                以引用名用于 INPUT。值加密保存，保存后不再显示。
              </p>
            </div>
            <el-button v-if="canManage" @click="open('secret')"
              >＋ 添加凭据</el-button
            >
          </div>
          <el-table :data="secrets" empty-text="暂未配置凭据"
            ><el-table-column prop="name" label="引用名" /><el-table-column
              label="状态"
              ><template #default="{ row }">{{
                row.enabled ? "已配置" : "已撤销"
              }}</template></el-table-column
            ><el-table-column label="操作" width="100"
              ><template #default="{ row }"
                ><el-button
                  v-if="canManage"
                  text
                  type="danger"
                  :disabled="!row.enabled"
                  @click="disable('secret', row)"
                  >撤销</el-button
                ></template
              ></el-table-column
            ></el-table>
          </template>
          </template>
          <el-alert
            v-if="tab === 'environment' && !configurationReady && !projectLoading"
            type="error"
            title="当前项目配置加载失败"
            :closable="false"
          >
            <el-button size="small" @click="load">重新加载</el-button>
          </el-alert>
        </template>
    <el-empty v-else description="选择或创建项目，开始编排测试" />
  </section>
  <el-dialog
    v-model="modal"
    :title="(editing ? '编辑' : '新建') + modalTitle"
    width="680px"
    destroy-on-close
    @closed="kind === 'secret' && (form.value = '')"
    ><el-form label-position="top"
      ><el-form-item v-if="['element', 'state'].includes(kind)" label="所属页面"
        ><el-select v-model="form.page_id" :disabled="!!editing"
          ><el-option
            v-for="page in pages.filter((p) => p.enabled)"
            :key="page.id"
            :label="page.name"
            :value="page.id" /></el-select></el-form-item
      ><el-form-item :label="kind === 'secret' ? '凭据引用名' : '业务名称'"
        ><el-input
          v-model="form.name"
          :placeholder="
            kind === 'secret' ? 'ruoyi.password' : '清晰描述业务用途'
          "
          maxlength="120" /></el-form-item
      ><el-form-item v-if="kind === 'project'" label="环境标识"><el-input v-model="form.env_code" /></el-form-item
      ><el-form-item v-if="kind==='page'" label="角色菜单">
        <div v-for="(row,i) in menuRows" :key="i" style="display:flex;gap:6px;margin-bottom:4px">
          <el-input v-model="row.role" placeholder="角色标识，如 student"/>
          <el-input v-model="row.name" placeholder="菜单名，如我的报修"/>
          <el-button text @click="menuRows.splice(i,1)">移除</el-button>
        </div>
        <el-button @click="menuRows.push({role:'',name:''})">添加角色菜单</el-button> 留空时向所有角色显示页面名
      </el-form-item>
      <template v-if="kind==='element'">
        <el-form-item label="所在区域"><el-input v-model="form.business.region" placeholder="如筛选区、查询结果"/></el-form-item>
        <el-form-item v-if="form.allowed_actions.includes('ASSERT')" label="表格列名">
          <el-select v-model="form.business.columns" multiple allow-create filterable default-first-option placeholder="仅表格填写，逐个输入实际表头并回车"/>
        </el-form-item>
        <el-form-item v-if="form.allowed_actions.includes('SELECT')" label="下拉选项">
          <el-select v-model="form.business.choices" multiple allow-create filterable default-first-option placeholder="逐个输入选项并回车"/>
          <el-checkbox v-model="form.business.remote">需输入关键词搜索</el-checkbox>
        </el-form-item>
        <el-form-item v-if="form.allowed_actions.includes('CLICK')" label="复选框"><el-checkbox v-model="form.business.checkbox">支持勾选和取消勾选</el-checkbox></el-form-item>
      </template>
      <el-form-item v-if="kind === 'page'" label="页面标识"><el-input v-model="form.page_key" placeholder="小写字母开头，可含数字、下划线和点" /></el-form-item
      ><el-form-item v-if="kind === 'element'" label="元素标识"><el-input v-model="form.element_key" placeholder="小写字母开头，可含数字、下划线和点" /></el-form-item
      ><el-form-item v-if="'description' in form" label="说明"
        ><el-input
          v-model="form.description"
          type="textarea"
          :rows="2" /></el-form-item
      ><el-form-item v-if="'purpose' in form" label="业务用途"
        ><el-input
          v-model="form.purpose"
          type="textarea"
          :rows="2" /></el-form-item
      ><el-form-item v-if="kind === 'page'" label="页面路径"
        ><el-input v-model="form.path" placeholder="/login" /></el-form-item
      ><template v-if="kind === 'element'"
        ><div class="form-grid">
          <el-form-item label="控件类型"
            ><el-select v-model="form.control_type" @change="controlChanged"
              ><el-option
                v-for="value in [
                  'input',
                  'textarea',
                  'button',
                  'link',
                  'text',
                  'native_select',
                  'element_select',
                ]"
                :key="value"
                :value="value"
                :label="value" /></el-select></el-form-item
          ><el-form-item label="定位类型"
            ><el-select v-model="form.locator_type"
              ><el-option
                v-for="value in ['id', 'css', 'xpath', 'text']"
                :key="value"
                :value="value"
                :label="value" /></el-select
          ></el-form-item>
        </div>
        <el-form-item label="主定位值"
          ><el-input
            v-model="form.locator_value"
            placeholder="只支持配置定位，不执行脚本" /></el-form-item
        ><el-form-item label="允许操作"
          ><el-checkbox-group v-model="form.allowed_actions"
            ><el-checkbox
              v-for="value in ['CLICK', 'INPUT', 'WAIT', 'SELECT', 'ASSERT']"
              :key="value"
              :value="value"
              >{{ value }}</el-checkbox
            ></el-checkbox-group
          ></el-form-item
        >
        <div class="form-grid">
          <el-form-item label="最小长度（可选）"
            ><el-input-number
              v-model="form.input_constraints.min_length"
              :min="0"
              :max="4096" /></el-form-item
          ><el-form-item label="最大长度（可选）"
            ><el-input-number
              v-model="form.input_constraints.max_length"
              :min="0"
              :max="4096"
          /></el-form-item>
        </div>
        <el-checkbox v-model="form.sensitive"
          >敏感元素，输入必须使用凭据引用</el-checkbox
        ><el-checkbox v-model="form.required">业务必填</el-checkbox></template
      ><template v-if="kind === 'state'"
        ><el-form-item label="项目内唯一状态标识"
          ><el-input
            v-model="form.code"
            placeholder="LoginReady" /></el-form-item
        ><el-form-item label="规则组合"
          ><el-radio-group v-model="form.rule.match"
            ><el-radio value="all">全部满足</el-radio
            ><el-radio value="any">至少一项满足</el-radio></el-radio-group
          ></el-form-item
        >
        <div
          v-for="(condition, index) in form.rule.conditions"
          :key="index"
          class="condition-row"
        >
          <el-select
            v-model="condition.type"
            @change="(type: string) => conditionType(condition, type)"
            ><el-option
              v-for="value in [
                'url_contains',
                'url_equals',
                'url_regex',
                'element_visible',
                'element_hidden',
                'text_present',
                'text_absent',
              ]"
              :key="value"
              :value="value" /></el-select
          ><el-input
            v-if="condition.type.startsWith('url_')"
            v-model="condition.value"
            placeholder="URL 判断目标"
          /><template v-else
            ><el-select v-model="condition.element_id" placeholder="选择元素"
              ><el-option
                v-for="el in elements.filter((e) => e.enabled)"
                :key="el.id"
                :label="el.name"
                :value="el.id" /></el-select
            ><el-input
              v-if="condition.type.startsWith('text_')"
              v-model="condition.expected_text"
              placeholder="期望文本" /></template
          ><el-button
            text
            type="danger"
            :disabled="form.rule.conditions.length === 1"
            @click="form.rule.conditions.splice(index, 1)"
            >移除</el-button
          >
        </div>
        <el-button
          text
          type="primary"
          @click="
            form.rule.conditions.push({ type: 'url_contains', value: '' })
          "
          >＋ 添加条件</el-button
        ></template
      ><el-form-item v-if="kind === 'secret'" label="凭据值"
        ><el-input
          v-model="form.value"
          type="password"
          autocomplete="new-password"
          show-password /></el-form-item
      ><el-form-item
        ><el-checkbox v-model="form.enabled">启用</el-checkbox></el-form-item
      ></el-form
    ><template #footer
      ><el-button @click="modal = false">取消</el-button
      ><el-button type="primary" :loading="busy" @click="save"
        >保存{{ modalTitle }}</el-button
      ></template
    ></el-dialog>
  <el-dialog
    :model-value="!!diagnosticElement"
    title="单元素定位诊断"
    width="620px"
    destroy-on-close
    @close="diagnosticElement = null"
  >
    <LocatorCheck
      v-if="diagnosticElement"
      :element="diagnosticElement"
      :cases="cases"
      @submitted="diagnosticSubmitted"
    />
  </el-dialog>
  <el-dialog v-model="memberOpen" title="项目成员" width="560px" destroy-on-close>
    <p class="muted">
      所有者由项目本身记录，不出现在成员表里。新增成员填平台账号（用户名），角色只有
      editor / viewer 两种；移除后下一次请求立即失效。
    </p>
    <el-form label-position="top" :disabled="memberBusy">
      <el-form-item label="平台账号">
        <el-input v-model="memberForm.username" placeholder="例如 verify_tester" />
      </el-form-item>
      <el-form-item label="项目角色">
        <el-radio-group v-model="memberForm.role">
          <el-radio value="viewer">只读</el-radio>
          <el-radio value="editor">协作（可编辑）</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-button type="primary" :loading="memberBusy" @click="addMember"
        >添加 / 更新成员</el-button
      >
    </el-form>
    <el-table :data="members.items" size="small" empty-text="还没有协作者">
      <el-table-column prop="username" label="账号" />
      <el-table-column label="角色" width="120">
        <template #default="{ row }">
          <el-tag size="small" :type="row.role === 'editor' ? 'warning' : 'info'">
            {{ row.role === "editor" ? "协作" : "只读" }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="90">
        <template #default="{ row }">
          <el-button text type="danger" @click="removeMember(row)"
            >移除</el-button
          >
        </template>
      </el-table-column>
    </el-table>
  </el-dialog>
  <el-dialog v-model="versionsOpen" title="历史版本" width="620px" destroy-on-close>
    <p class="muted">
      每次修改步骤或元数据之前都会存一版，最多保留 20 版。回滚本身也会先存一版，所以撤销也能撤销。
    </p>
    <el-table :data="versions" size="small" v-loading="versionBusy" empty-text="还没有历史版本">
      <el-table-column prop="created_at" label="时间" width="180" />
      <el-table-column prop="reason" label="来源" width="170" />
      <el-table-column prop="steps" label="步数" width="70" />
      <el-table-column label="操作" width="90">
        <template #default="{ row }">
          <el-button v-if="canEditCases && !versionCase?.archived_at" text type="primary" @click="restoreVersion(row)"
            >回滚</el-button
          >
        </template>
      </el-table-column>
    </el-table>
  </el-dialog>
  <el-dialog v-model="bulkOpen" title="批量替换元素引用" width="560px" destroy-on-close>
    <p class="muted">
      把本项目中所有步骤对「源元素」的引用换成「目标元素」。每条被改动的用例都会先存一版，可以逐条回滚。
    </p>
    <el-form label-position="top" :disabled="bulkBusy">
      <el-form-item label="源元素（将被替换掉）">
        <el-select v-model="bulk.source_element_id" filterable placeholder="选择元素">
          <el-option
            v-for="item in elements"
            :key="item.id"
            :label="item.name"
            :value="item.id"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="目标元素（替换为）">
        <el-select v-model="bulk.target_element_id" filterable placeholder="选择元素">
          <el-option
            v-for="item in elements"
            :key="item.id"
            :label="item.name"
            :value="item.id"
          />
        </el-select>
      </el-form-item>
      <el-button type="primary" :loading="bulkBusy" @click="runBulkReplace"
        >开始替换</el-button
      >
    </el-form>
  </el-dialog>
  <ElementScan
    v-if="selected"
    v-model:open="scanOpen"
    :project-id="selected.id"
    :pages="pages"
    :can-write="canWrite"
    @imported="load()"
  />
  <StateProbe v-if="selected" v-model:open="probeOpen" :project-id="selected.id" />
  <!-- 资源库抽屉：页面 / 元素 / 页面状态 / 准备模板。
       它们只在写用例时被取用，所以不占主舞台；但必须能搜，520 个元素平铺比 tab 更难找。 -->
  <el-drawer
    v-if="selected"
    v-model="assetDrawer"
    title="资源库"
    size="min(920px, 96vw)"
    destroy-on-close
  >
    <el-button v-if="canManage && !pages.length && !projectLoading" type="primary" plain @click="installCatalog">导入设备资产系统页面和控件</el-button>
    <div class="drawer-bar">
      <el-radio-group v-model="resourceTab" size="small" aria-label="资源类型">
        <el-radio-button v-for="item in RESOURCE_TABS" :key="item.name" :value="item.name">
          {{ item.label }}
        </el-radio-button>
      </el-radio-group>
      <el-input
        v-if="resourceTab !== 'templates'"
        v-model="resourceQuery"
        clearable
        placeholder="搜索名称 / 路径 / 定位"
        style="width: 260px"
      />
      <span class="stage-spacer" />
      <el-button text @click="assetDrawer = false">关闭</el-button>
    </div>
    <el-skeleton
      v-if="resourceTab !== 'pages' && !stepResourcesReady && stepResourcesLoading"
      :rows="5"
      animated
     />
    <el-alert
      v-else-if="resourceTab !== 'pages' && !stepResourcesReady"
      type="error"
      :closable="false"
      title="资源加载失败"
    >
      <el-button size="small" @click="load">重新加载</el-button>
    </el-alert>
    <TemplateManager
      v-else-if="resourceTab === 'templates'"
      :readonly="!canWrite"
      :can-manage="canManage"
      :project-id="selected.id"
      :cases="cases"
      :elements="elements"
      :states="states"
      :secrets="secrets"
    />
    <el-table v-else-if="resourceTab === 'datasets'" :data="datasets.filter(d => d.name.includes(resourceQuery) || d.code.includes(resourceQuery))" empty-text="暂无数据集">
      <el-table-column prop="name" label="数据集" />
      <el-table-column prop="code" label="标识" />
      <el-table-column label="状态"><template #default="{ row }">{{ row.enabled ? "启用" : "停用" }}</template></el-table-column>
      <el-table-column v-if="canWrite" label="操作" width="210"><template #default="{ row }">
        <el-button v-if="row.enabled" text @click="disable('dataset',row)">停用</el-button>
        <el-button v-else-if="canManage" text @click="manage('dataset',row,'enable')">启用</el-button>
        <el-button v-if="canManage" text type="danger" @click="manage('dataset',row,'purge')">永久删除</el-button>
      </template></el-table-column>
    </el-table>
    <AssetTable
      v-else
      :kind="currentKind"
      :rows="resourceRows"
      :can-write="canWrite"
      :can-manage="canManage"
      @manage="(row,action) => manage(currentKind,row,action)"
      @create="open(currentKind)"
      @edit="open(currentKind, $event)"
      @disable="disable(currentKind, $event)"
      @bulk="bulkOpen = true"
      @scan="scanOpen = true"
      @probe="probeOpen = true"
    />
  </el-drawer>
</template>




<style scoped>
.extra-origins { margin: 12px 0 18px; }
.extra-origins summary { cursor: pointer; color: var(--el-color-primary); margin-bottom: 8px; }
</style>
