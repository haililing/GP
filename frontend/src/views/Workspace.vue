<script setup lang="ts">
function clone<T>(value: T): T {
  return value === undefined ? value : JSON.parse(JSON.stringify(value));
}
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, all, errorMessage } from "../api";
import StepEditor from "../components/StepEditor.vue";
import ResultsPanel from "../components/ResultsPanel.vue";
import LocatorCheck from "../components/LocatorCheck.vue";
import TaskHistory from "../components/TaskHistory.vue";
import TemplateManager from "../components/TemplateManager.vue";
const route = useRoute(),
  router = useRouter();
const diagnosticElement = ref<any>(null);

const projects = ref<any[]>([]),
  selected = ref<any>(null),
  pages = ref<any[]>([]),
  elements = ref<any[]>([]),
  states = ref<any[]>([]),
  cases = ref<any[]>([]),
  secrets = ref<any[]>([]);
const tab = ref("pages"),
  busy = ref(false),
  environment = ref<any>({
    base_url: "http://127.0.0.1",
    allowed_origins: ["http://127.0.0.1"],
    description: "",
  }),
  originText = ref("http://127.0.0.1");
const modal = ref(false),
  kind = ref("project"),
  editing = ref<any>(null),
  form = ref<any>({}),
  selectedCases = ref<number[]>([]),
  stepCase = ref<any>(null),
  resultId = ref<number | null>(null),
  resultOpen = ref(false);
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
  tab.value === "pages"
    ? pages.value
    : tab.value === "elements"
      ? elements.value
      : tab.value === "states"
        ? states.value
        : cases.value,
);
const currentKind = computed(
  () =>
    ({ pages: "page", elements: "element", states: "state", cases: "case" })[
      tab.value
    ] || "page",
);
async function refreshProjects() {
  projects.value = await all("/projects");
}
async function choose(project: any) {
  selected.value = project;
  stepCase.value = null;
  selectedCases.value = [];
  await load();
}
async function load() {
  if (!selected.value) return;
  busy.value = true;
  try {
    const pid = selected.value.id;
    const [p, c, s, env] = await Promise.all([
      all(`/projects/${pid}/pages`),
      all(`/test-cases?project_id=${pid}`),
      all(`/projects/${pid}/secrets`),
      api("get", `/projects/${pid}/environment`),
    ]);
    pages.value = p;
    cases.value = c;
    secrets.value = s;
    const children = await Promise.all(
      p.map(async (page: any) => ({
        elements: await all(`/pages/${page.id}/elements`),
        states: await all(`/pages/${page.id}/states`),
      })),
    );
    elements.value = children.flatMap((x) => x.elements);
    states.value = children.flatMap((x) => x.states);
    if (env) {
      environment.value = {
        base_url: env.base_url,
        allowed_origins: env.allowed_origins,
        description: env.description,
      };
      originText.value = env.allowed_origins.join("\n");
    } else {
      environment.value = {
        base_url: "http://127.0.0.1",
        allowed_origins: ["http://127.0.0.1"],
        description: "",
      };
      originText.value = "http://127.0.0.1";
    }
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
onMounted(async () => {
  try {
    await refreshProjects();
    const taskId = Number(route.query.task);
    if (Number.isSafeInteger(taskId) && taskId > 0) {
      const task = await api("get", `/tasks/${taskId}`);
      const project = projects.value.find((p) => p.id === task.project_id);
      if (project) await choose(project);
      resultId.value = task.id;
      resultOpen.value = true;
    } else if (projects.value.length) await choose(projects.value[0]);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
});
function open(type: string, row?: any) {
  kind.value = type;
  editing.value = row || null;
  const defaults: any = {
    project: { name: "", description: "", enabled: true },
    page: { name: "", purpose: "", path: "/", enabled: true },
    element: {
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
    case: {
      name: "",
      description: "",
      enabled: true,
      project_id: selected.value?.id,
    },
    secret: { name: "", value: "", enabled: true },
  };
  form.value = row
    ? Object.fromEntries(
        Object.keys(defaults[type]).map((k) => [k, clone(row[k])]),
      )
    : defaults[type];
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
async function save() {
  busy.value = true;
  try {
    let path = "",
      method = editing.value ? "patch" : "post";
    const data = clone(form.value);
    if (kind.value === "project")
      path = editing.value ? `/projects/${editing.value.id}` : "/projects";
    if (kind.value === "page")
      path = editing.value
        ? `/pages/${editing.value.id}`
        : `/projects/${selected.value.id}/pages`;
    if (["element", "state"].includes(kind.value)) {
      const pageId = data.page_id;
      delete data.page_id;
      path = editing.value
        ? `/${kind.value === "element" ? "elements" : "states"}/${editing.value.id}`
        : `/pages/${pageId}/${kind.value === "element" ? "elements" : "states"}`;
    }
    if (kind.value === "case")
      path = editing.value ? `/test-cases/${editing.value.id}` : "/test-cases";
    if (kind.value === "secret") {
      path = `/projects/${selected.value.id}/secrets`;
      method = "post";
    }
    const row = await api(method, path, data);
    modal.value = false;
    if (kind.value === "secret") form.value.value = "";
    ElMessage.success("已保存");
    if (kind.value === "project") {
      await refreshProjects();
      await choose(row);
    } else await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
async function disable(type: string, row: any) {
  try {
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
    }[type];
    await api("delete", `/${resource}/${row.id}`);
    await refreshProjects();
    await load();
    ElMessage.success("已停用");
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(errorMessage(e));
  }
}
async function saveEnvironment() {
  try {
    environment.value.allowed_origins = originText.value
      .split("\n")
      .map((x) => x.trim())
      .filter(Boolean);
    await api(
      "put",
      `/projects/${selected.value.id}/environment`,
      environment.value,
    );
    ElMessage.success("默认环境已保存");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
const creationKey = ref("");
async function createTask() {
  if (!selectedCases.value.length)
    return ElMessage.warning("请选择至少一个启用用例");
  busy.value = true;
  if (!creationKey.value) creationKey.value = crypto.randomUUID();
  try {
    const task = await api(
      "post",
      "/tasks",
      { project_id: selected.value.id, case_ids: selectedCases.value },
      { "Idempotency-Key": creationKey.value },
    );
    creationKey.value = "";
    await api("post", `/tasks/${task.id}/submit`, {});
    await load();
    showResult(task.id);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
function showResult(id: number) {
  resultId.value = id;
  resultOpen.value = true;
  router.replace({
    query: { ...route.query, task: id, case: undefined, step: undefined },
  });
}
watch(resultOpen, (open) => {
  if (!open)
    router.replace({
      query: {
        ...route.query,
        task: undefined,
        case: undefined,
        step: undefined,
      },
    });
});
async function diagnosticSubmitted(id: number) {
  diagnosticElement.value = null;
  await load();
  showResult(id);
}
function changedSelection() {
  creationKey.value = "";
}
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
</script>
<template>
  <div class="page-heading">
    <div>
      <span class="eyebrow">TEST WORKSPACE</span>
      <h1>测试工作台<span class="title-dot">.</span></h1>
      <p>从测试资产出发，完成一次真实的浏览器验证。</p>
    </div>
    <el-button type="primary" @click="open('project')">＋ 新建项目</el-button>
  </div>
  <div class="workspace-grid">
    <section class="project-rail">
      <div class="rail-heading">
        我的项目 <span>{{ projects.length }}</span>
      </div>
      <el-empty
        v-if="!projects.length"
        description="先创建一个测试项目"
        :image-size="65"
      /><button
        v-for="project in projects"
        :key="project.id"
        class="project-item"
        :class="{ active: selected?.id === project.id }"
        @click="choose(project)"
      >
        <span class="project-icon">{{ project.name.slice(0, 1) }}</span
        ><span
          ><strong>{{ project.name }}</strong
          ><small
            >{{ project.enabled ? "可用" : "已停用" }} · #{{
              project.id
            }}</small
          ></span
        >
      </button>
    </section>
    <section class="work-content" v-loading="busy">
      <template v-if="selected"
        ><div class="project-heading">
          <div>
            <span class="eyebrow"
              >PROJECT / {{ String(selected.id).padStart(2, "0") }}</span
            >
            <h2>
              {{ selected.name }}
              <el-tag
                size="small"
                :type="selected.enabled ? 'success' : 'info'"
                >{{ selected.enabled ? "启用" : "停用" }}</el-tag
              >
            </h2>
            <p class="muted">
              {{
                selected.description ||
                "为页面配置业务含义，让步骤拥有清晰的执行依据。"
              }}
            </p>
          </div>
          <div>
            <el-button text @click="open('project', selected)"
              >编辑项目</el-button
            ><el-button text type="danger" @click="disable('project', selected)"
              >停用</el-button
            >
          </div>
        </div>
        <el-tabs v-model="tab" @tab-change="stepCase = null"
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
            label="环境与凭据"
            name="environment" /></el-tabs
        ><template v-if="['pages', 'elements', 'states', 'cases'].includes(tab)"
          ><template v-if="tab === 'cases' && stepCase"
            ><div class="section-toolbar">
              <h3>{{ stepCase.name }} · 步骤编排</h3>
              <el-button @click="stepCase = null">返回用例</el-button>
            </div>
            <StepEditor
              :case-id="stepCase.id"
              :project-id="selected.id"
              :elements="elements"
              :states="states"
              :secrets="secrets" /></template
          ><template v-else
            ><div class="section-toolbar">
              <span class="muted"
                >{{ currentRows.length }} 个{{ titles[currentKind] }}</span
              ><el-button @click="open(currentKind)"
                >＋ 新建{{ titles[currentKind] }}</el-button
              >
            </div>
            <el-table :data="currentRows" empty-text="尚未配置，点击右上方添加"
              ><el-table-column
                prop="name"
                label="业务名称"
                min-width="150"
              /><el-table-column
                v-if="tab === 'pages'"
                prop="path"
                label="页面路径"
                min-width="140"
              /><el-table-column
                v-if="tab === 'elements'"
                prop="locator_value"
                label="当前主定位"
                min-width="200"
                show-overflow-tooltip
              /><el-table-column
                v-if="tab === 'states'"
                prop="code"
                label="状态标识"
                min-width="150"
              /><el-table-column label="状态" width="85"
                ><template #default="{ row }"
                  ><el-tag
                    size="small"
                    :type="row.enabled ? 'success' : 'info'"
                    >{{ row.enabled ? "启用" : "停用" }}</el-tag
                  ></template
                ></el-table-column
              ><el-table-column
                label="操作"
                :width="tab === 'cases' ? 310 : tab === 'elements' ? 250 : 150"
                ><template #default="{ row }"
                  ><el-button
                    v-if="tab === 'cases'"
                    text
                    type="primary"
                    @click="stepCase = row"
                    >编排步骤</el-button
                  ><el-button v-if="tab === 'cases'" text @click="copyCase(row)"
                    >复制用例</el-button
                  ><el-button
                    v-if="tab === 'elements'"
                    text
                    type="primary"
                    :disabled="!row.enabled"
                    @click="diagnosticElement = row"
                    >定位诊断</el-button
                  ><el-button text @click="open(currentKind, row)"
                    >编辑</el-button
                  ><el-button
                    text
                    type="danger"
                    @click="disable(currentKind, row)"
                    >停用</el-button
                  ></template
                ></el-table-column
              ></el-table
            ></template
          ></template
        ><template v-if="tab === 'tasks'"
          ><div class="run-box">
            <div>
              <h3>创建执行任务</h3>
              <p class="muted">
                按选择顺序串行执行。提交时冻结当前配置，后续修改影响新任务。
              </p>
            </div>
            <el-select
              v-model="selectedCases"
              multiple
              filterable
              placeholder="依次选择启用用例"
              @change="changedSelection"
              ><el-option
                v-for="item in cases.filter((c) => c.enabled)"
                :key="item.id"
                :label="item.name"
                :value="item.id" /></el-select
            ><el-button type="primary" :loading="busy" @click="createTask"
              >提交执行 →</el-button
            >
          </div>
          <div class="section-toolbar">
            <h3>任务记录</h3>
            <el-button text @click="load">刷新</el-button>
          </div>
          <TaskHistory :project-id="selected.id" /> </template
        ><TemplateManager
          v-if="tab === 'templates'"
          :project-id="selected.id"
          :cases="cases"
          :elements="elements"
          :states="states"
          :secrets="secrets"
        />
        <template v-if="tab === 'environment'"
          ><div class="settings-block">
            <h3>默认访问环境</h3>
            <el-form label-position="top"
              ><el-form-item label="访问地址"
                ><el-input
                  v-model="environment.base_url"
                  placeholder="http://127.0.0.1" /></el-form-item
              ><el-form-item label="允许来源（每行一个完整来源，含非默认端口）"
                ><el-input
                  v-model="originText"
                  type="textarea"
                  :rows="3" /></el-form-item
              ><el-form-item label="说明"
                ><el-input v-model="environment.description" /></el-form-item
              ><el-button type="primary" @click="saveEnvironment"
                >保存环境</el-button
              ></el-form
            >
          </div>
          <div class="section-toolbar">
            <div>
              <h3>安全凭据</h3>
              <p class="muted">
                以引用名用于 INPUT。值加密保存，保存后不再显示。
              </p>
            </div>
            <el-button @click="open('secret')">＋ 添加凭据</el-button>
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
                  text
                  type="danger"
                  :disabled="!row.enabled"
                  @click="disable('secret', row)"
                  >撤销</el-button
                ></template
              ></el-table-column
            ></el-table
          ></template
        ></template
      ><el-empty v-else description="选择或创建项目，开始编排测试" />
    </section>
  </div>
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
    ></el-dialog
  ><el-drawer v-model="resultOpen" title="执行结果" size="78%" destroy-on-close
    ><ResultsPanel v-if="resultId" :task-id="resultId"
  /></el-drawer>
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
</template>
