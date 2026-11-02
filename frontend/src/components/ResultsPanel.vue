<script setup lang="ts">
import { ref, watch, onUnmounted } from "vue";
import { ElMessage } from "element-plus";
import { api, all, http, errorMessage } from "../api";
const props = defineProps<{ taskId: number }>();
const task = ref<any>(null),
  cases = ref<any[]>([]),
  logs = ref<any[]>([]),
  busy = ref(false),
  image = ref(""),
  imageOpen = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
const names: Record<string, string> = {
  CREATED: "待提交",
  QUEUED: "排队中",
  RUNNING: "执行中",
  COMPLETED: "已完成",
  FAILED: "任务失败",
  INTERRUPTED: "执行中断",
  CANCELLED: "已取消",
  PENDING: "未开始",
  PASS: "通过",
  FAIL: "失败",
  SKIPPED: "跳过",
};
function date(value: any) {
  return value
    ? new Date(value).toLocaleString("zh-CN", { hour12: false })
    : "—";
}
async function load() {
  if (timer) clearTimeout(timer);
  busy.value = true;
  try {
    const [t, r, l] = await Promise.all([
      api("get", `/tasks/${props.taskId}`),
      api("get", `/tasks/${props.taskId}/results`),
      all(`/tasks/${props.taskId}/logs`),
    ]);
    task.value = t;
    cases.value = r.cases;
    logs.value = l;
    if (["QUEUED", "RUNNING"].includes(t.status))
      timer = setTimeout(load, 3000);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  } finally {
    busy.value = false;
  }
}
watch(() => props.taskId, load, { immediate: true });
onUnmounted(() => {
  if (timer) clearTimeout(timer);
  if (image.value) URL.revokeObjectURL(image.value);
});
async function screenshot(id: number) {
  try {
    const res = await http.get(`/artifacts/${id}`, { responseType: "blob" });
    if (image.value) URL.revokeObjectURL(image.value);
    image.value = URL.createObjectURL(res.data);
    imageOpen.value = true;
  } catch (e: any) {
    if (e.response?.data instanceof Blob) {
      try {
        e.response.data = JSON.parse(await e.response.data.text());
      } catch {
        /* retain connection error */
      }
    }
    ElMessage.error(errorMessage(e));
  }
}
async function submit() {
  try {
    await api("post", `/tasks/${props.taskId}/submit`, {});
    await load();
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
</script>
<template>
  <div v-if="task" v-loading="busy">
    <div class="section-toolbar">
      <div>
        <span class="eyebrow">TASK #{{ task.id }}</span>
        <h2>
          {{ names[task.status] }}
          <el-tag
            :type="
              task.status === 'COMPLETED'
                ? 'info'
                : task.status === 'RUNNING'
                  ? 'warning'
                  : 'danger'
            "
            >{{ task.status }}</el-tag
          >
        </h2>
      </div>
      <div>
        <el-button @click="load">刷新结果</el-button
        ><el-button
          v-if="task.status === 'CREATED'"
          type="primary"
          @click="submit"
          >提交执行</el-button
        >
      </div>
    </div>
    <div class="result-meta">
      <span>提交 {{ date(task.submitted_at) }}</span
      ><span>开始 {{ date(task.started_at) }}</span
      ><span>结束 {{ date(task.finished_at) }}</span>
    </div>
    <el-alert
      v-if="task.message"
      :title="task.message"
      :type="task.error_code ? 'error' : 'info'"
      :closable="false"
    />
    <p class="muted">
      生命周期“已完成”表示所有用例处理结束；业务结果请查看各用例与步骤。
    </p>
    <el-empty
      v-if="!cases.length"
      description="任务尚未提交，暂无执行结果"
    /><el-collapse
      ><el-collapse-item v-for="item in cases" :key="item.id" :name="item.id"
        ><template #title
          ><div class="case-title">
            <el-tag
              :type="
                item.status === 'PASS'
                  ? 'success'
                  : item.status === 'FAIL' || item.status === 'INTERRUPTED'
                    ? 'danger'
                    : 'info'
              "
              >{{ names[item.status] }}</el-tag
            ><strong>{{ item.case_name }}</strong
            ><span class="muted">{{ item.duration_ms ?? "—" }} ms</span>
          </div></template
        >
        <div class="muted">
          {{ date(item.started_at) }} → {{ date(item.finished_at) }}
        </div>
        <div v-for="step in item.steps" :key="step.id" class="result-step">
          <div class="section-toolbar">
            <div>
              <span class="step-number">{{ step.step_no }}</span
              ><strong>{{ step.keyword_code }}</strong>
              <el-tag
                size="small"
                :type="
                  step.status === 'PASS'
                    ? 'success'
                    : step.status === 'FAIL'
                      ? 'danger'
                      : 'info'
                "
                >{{ names[step.status] }}</el-tag
              >
              <span class="muted">{{
                step.snapshot?.element?.name ||
                step.snapshot?.params?.path ||
                ""
              }}</span>
            </div>
            <span class="muted">{{ step.duration_ms ?? "—" }} ms</span>
          </div>
          <p v-if="step.message">
            {{ step.error_code ? step.error_code + " · " : ""
            }}{{ step.message }}
          </p>
          <div class="muted">
            {{ date(step.started_at) }} → {{ date(step.finished_at) }}<br />当前
            URL：{{ step.current_url || "—" }}<br />截图：{{
              step.screenshot_status
            }}
            {{ step.screenshot_reason || "" }}
            <el-button
              v-if="step.artifact_id"
              text
              type="primary"
              @click="screenshot(step.artifact_id)"
              >查看截图</el-button
            >
          </div>
          <details v-if="Object.keys(step.evidence || {}).length">
            <summary>查看断言与状态检查</summary>
            <pre>{{ JSON.stringify(step.evidence, null, 2) }}</pre>
          </details>
        </div></el-collapse-item
      ></el-collapse
    >
    <h3 class="subheading">
      执行日志 <small class="muted">{{ logs.length }} 条</small>
    </h3>
    <div v-for="entry in logs" :key="entry.id" class="log-row">
      <time>{{ date(entry.created_at) }}</time
      ><el-tag
        size="small"
        :type="entry.level === 'ERROR' ? 'danger' : 'info'"
        >{{ entry.event }}</el-tag
      ><span>{{ entry.message }}</span>
    </div>
  </div>
  <el-dialog v-model="imageOpen" title="执行证据" width="85%"
    ><img :src="image" alt="执行截图" style="width: 100%"
  /></el-dialog>
</template>
