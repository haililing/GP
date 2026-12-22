<script setup lang="ts">
// Settings.vue　执行与关键字设置。
// 上半部分维护运行默认参数，下半部分维护关键字分类、说明和附加限制。

import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, errorMessage } from "../api";
import { keywordDirectory } from "../keywordDirectory";
import KeywordGuide from "../components/KeywordGuide.vue";
const config = ref<any>(null),
  keywords = ref<any[]>([]);
const search = ref("");

// 执行配置与关键字目录独立加载。按请求顺序解构，返回先后不影响对应关系。
onMounted(async () => {
  try {
    [config.value, keywords.value] = await Promise.all([
      api("get", "/settings/execution"),
      keywordDirectory(),
    ]);
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
});
// 自动化执行环境管理保存浏览器、超时和截图策略，供后续提交的任务使用。并发上限在下次调度时读取。
async function save() {
  try {
    await api("put", "/settings/execution", config.value);
    ElMessage.success("执行配置已保存，并发上限在下次领取任务时生效");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
// 关键字管理 · 保存目录设置
// 测试关键字目录管理按编码逐行保存分类、说明、参数限制和启停状态，其他行的编辑保留在本地。
async function saveKeyword(row: any) {
  try {
    // 只更新当前行允许维护的字段。关键字代码放在请求路径中，决定修改哪条目录记录。
    const saved = await api("patch", `/keywords/${row.code}`, {
      description: row.description,
      enabled: row.enabled,
      policy: {
        ...row.policy,

        // 表单未设置上限时传 null，表示移除额外限制，基础参数规则仍然有效。
        max_literal_length: row.policy.max_literal_length || null,
        max_timeout_ms: row.policy.max_timeout_ms || null,
      },
    });

    // 用后端确认后的值更新原对象，这一行的开关、说明和参数限制就会一起刷新。
    Object.assign(row, saved, {
      help: saved.help?.scenario ? saved.help : row.help,
    });
    ElMessage.success("关键字配置已保存");
  } catch (e) {
    ElMessage.error(errorMessage(e));
  }
}
</script>
<template>
  <div class="page-heading">
    <div>
      <span class="eyebrow">EXECUTION SETTINGS</span>
      <h1>执行与关键字<span class="title-dot">.</span></h1>
      <p>浏览器、超时和截图策略在任务提交时冻结，历史任务保留原配置。</p>
    </div>
  </div>
  <section class="panel settings-layout">
    <div v-if="config" class="settings-block">
      <h2>浏览器执行策略</h2>
      <el-form label-position="top"
        ><el-form-item label="任务浏览器">
          <el-radio-group v-model="config.browser">
            <el-radio-button value="chromium">Chromium</el-radio-button>
            <el-radio-button value="firefox">Firefox</el-radio-button>
          </el-radio-group>
          <p v-if="config.browser === 'firefox'" class="muted">
            Firefox 会阻止页面的 HTTP 重定向，请使用最终页面地址。
          </p> </el-form-item
        ><el-form-item label="浏览器模式"
          ><el-radio-group v-model="config.headless"
            ><el-radio :value="true">无头</el-radio
            ><el-radio :value="false">有头</el-radio></el-radio-group
          ></el-form-item
        ><el-form-item label="最大并发任务数">
          <el-radio-group v-model="config.max_concurrent_tasks">
            <el-radio-button :value="1">1 · 串行</el-radio-button>
            <el-radio-button :value="2">2 · 不同环境并行</el-radio-button>
          </el-radio-group>
          <p class="muted">
            下次领取任务时生效。同一环境独占至恢复完成，单个任务内按顺序执行。
          </p> </el-form-item
        ><el-form-item label="默认步骤超时（毫秒）"
          ><el-input-number
            v-model="config.step_timeout_ms"
            :min="100"
            :max="120000" /></el-form-item
        ><el-form-item label="浏览器启动超时（毫秒）"
          ><el-input-number
            v-model="config.browser_start_timeout_ms"
            :min="1000"
            :max="120000" /></el-form-item
        ><el-form-item label="任务总超时（毫秒）"
          ><el-input-number
            v-model="config.task_timeout_ms"
            :min="1000"
            :max="3600000" /></el-form-item
        ><el-form-item label="截图独立预算（毫秒）"
          ><el-input-number
            v-model="config.screenshot_timeout_ms"
            :min="100"
            :max="10000" /></el-form-item
        ><el-form-item label="截图策略"
          ><el-radio-group v-model="config.screenshot_policy"
            ><el-radio value="failure">失败时尝试截图</el-radio
            ><el-radio value="all">每步额外截图</el-radio></el-radio-group
          ></el-form-item
        ><el-button type="primary" @click="save"
          >保存执行配置</el-button
        ></el-form
      >
    </div>
    <div>
      <h2>内置关键字</h2>
      <p class="muted">
        附加规则在生成、保存和提交时生效。清空限制即可使用内置规则。
      </p>
      <el-input
        v-model="search"
        placeholder="搜索关键字、分类或用途，如“下拉框”"
        clearable
      />
      <article
        v-for="row in keywords.filter((k) =>
          [k.code, k.policy.category, k.help.scenario]
            .join(' ')
            .toLowerCase()
            .includes(search.trim().toLowerCase()),
        )"
        :key="row.code"
        class="keyword-card"
      >
        <div class="section-toolbar">
          <strong
            >{{ row.code }}
            <small class="muted">v{{ row.version }}</small></strong
          ><el-switch v-model="row.enabled" active-text="启用" />
        </div>
        <el-form label-position="top">
          <el-form-item label="分类"
            ><el-input v-model="row.policy.category" maxlength="30"
          /></el-form-item>
          <el-form-item label="说明"
            ><el-input v-model="row.description" type="textarea" :rows="2"
          /></el-form-item>
          <details>
            <summary>参数规则与限制</summary>
            <KeywordGuide :help="row.help" />
            <h3>管理员附加限制</h3>
            <p class="muted">
              留空时使用上面的内置规则。文本上限按每个直接填写的字符串分别计算。超时上限只限制步骤中手动填写的超时时间，1000
              毫秒等于 1 秒。
            </p>
            <p v-if="row.choice_values.length" class="muted">
              下方选中的选项将禁止使用，请至少保留一种可用选项。
            </p>
            <el-form-item
              v-if="row.choice_values.length"
              :label="'禁用的参数选项（' + row.choice_field + '）'"
            >
              <el-select
                multiple
                v-model="row.policy.excluded"
                clearable
                placeholder="默认允许全部内置选项"
              >
                <el-option
                  v-for="v in row.choice_values"
                  :key="v"
                  :label="v"
                  :value="v"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="单个文本参数长度上限（字符）">
              <el-input-number
                v-model="row.policy.max_literal_length"
                :min="1"
                :max="20000"
                :precision="0"
                placeholder="不限"
              />
            </el-form-item>
            <el-form-item label="自定义步骤超时上限（毫秒）">
              <el-input-number
                v-model="row.policy.max_timeout_ms"
                :min="100"
                :max="120000"
                :precision="0"
                placeholder="不限"
              />
            </el-form-item>
          </details> </el-form
        ><el-button text type="primary" @click="saveKeyword(row)"
          >保存关键字配置</el-button
        >
      </article>
    </div>
  </section>
</template>
