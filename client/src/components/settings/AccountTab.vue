<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { ClientConfig } from '../../api/sidecar'
import { api } from '../../api/sidecar'
import { useToast } from '../../composables/useToast'
import { errorToastText } from '../../utils/errorText'
import { isServerUrlConfigured } from '../../utils/validate'

/** 设置 · 账号分组：姓名 / 服务器地址（含测试连接）/ API Key */
const props = defineProps<{
  form: ClientConfig
  saved: ClientConfig | null
  /** 外壳 /status 轮询带下来的服务器连通状态 */
  serverOk: boolean
  /** 保存校验失败的字段；改正后红框和内联提示立即消失 */
  invalidField?: string
  guided?: boolean
}>()
/** form 语义化：Enter 直接保存（与 Ctrl+S 同路），密码框也消掉浏览器的 not-in-form 警告 */
const emit = defineEmits<{ submit: [] }>()

const { toast } = useToast()
const showKey = ref(false)
const testing = ref(false)

// 留空 = 仅本机使用（合法）；填了就必须是有效的非本机地址
const urlFilled = computed(() => !!props.form.server_url.trim())
const urlOk = computed(() => !urlFilled.value || isServerUrlConfigured(props.form.server_url))
const changed = computed(() => props.form.server_url !== props.saved?.server_url || props.form.api_key !== props.saved?.api_key)
const verdict = ref<{ ok: boolean; message: string } | null>(null)
let requestId = 0
function invalidateTest() {
  requestId++
  testing.value = false
  verdict.value = null
}
watch([() => props.form.server_url, () => props.form.api_key], invalidateTest)
onBeforeUnmount(invalidateTest)
const nameInvalid = computed(() => props.invalidField === 'employee_name' && !props.form.employee_name.trim())
const urlInvalid = computed(() => props.invalidField === 'server_url' && !urlOk.value)
const keyInvalid = computed(() => props.invalidField === 'api_key' && urlFilled.value && !props.form.api_key.trim())

/**
 * 测试连接：用**表单里此刻填的**地址和 Key 真发一次请求。
 *
 * 以前的实现打 /status，而 /status 读的是磁盘上的旧配置 —— 员工改了地址点测试，
 * 提示里打印的是新地址，实际测的是老地址：说"连接成功"，一保存就连不上。
 * 现在四档结论分开报，"地址不通"和"Key 不对"是两句完全不同的话。
 */
async function testConnection() {
  if (testing.value) return false
  if (!urlOk.value) {
    toast('请填写主管提供的完整服务器地址，不能用本机地址', 'error')
    return
  }
  testing.value = true
  verdict.value = null
  const id = ++requestId
  try {
    const { ok, result } = await api.testConfig(props.form.server_url.trim().replace(/\/+$/, ''), props.form.api_key.trim())
    if (id !== requestId) return false
    verdict.value = { ok: ok && result?.level === 'ok', message: result?.message || '服务器未返回有效的检测结果' }
    return verdict.value.ok
  } catch (e) {
    // 连不上时 e.message 就是 `Failed to fetch` 这类浏览器原文，员工读不懂；
    // 过一层换成「连不上本地服务」，原文落到 toast 第二行供报障
    if (id === requestId) verdict.value = { ok: false, message: errorToastText(e instanceof Error ? e.message : '连接失败') }
  } finally {
    if (id === requestId) testing.value = false
  }
}
defineExpose({ testConnection })
</script>

<template>
  <!-- form 包裹：Enter 提交=保存；组内按钮一律 type=button，不触发提交 -->
  <form novalidate @submit.prevent="emit('submit')">
  <div class="field">
    <label for="account-name">员工姓名<span class="req" aria-hidden="true">*</span></label>
    <input id="account-name" v-model="form.employee_name" type="text" aria-label="员工姓名" data-focus-field="employee_name" placeholder="例如：张三" :class="{ 'input-error': nameInvalid }" :aria-invalid="nameInvalid" aria-describedby="account-name-hint" />
    <div id="account-name-hint" class="hint" :class="{ error: nameInvalid }">{{ nameInvalid ? '请填写员工姓名，主管后台按姓名统计' : '主管后台按这个姓名统计工作量，请与公司内部称呼一致' }}</div>
  </div>
  <div class="field">
    <label for="account-server">服务器地址<span class="opt">（选填，连接后自动同步）</span></label>
    <div class="row center">
      <input id="account-server" v-model="form.server_url" type="url" inputmode="url" spellcheck="false" autocomplete="off" aria-label="服务器地址" data-focus-field="server_url" placeholder="http://192.168.1.10:8080" :class="{ 'input-error': urlInvalid }" :aria-invalid="urlInvalid" aria-describedby="account-server-hint" />
      <button v-if="!guided" type="button" class="btn ghost sm input-action-btn" :disabled="testing" @click="testConnection">
        {{ testing ? '测试中…' : '测试连接' }}
      </button>
    </div>
    <div id="account-server-hint" class="hint" :class="{ error: urlInvalid }" role="status">
      <template v-if="urlInvalid">服务器地址需以 http:// 开头且不能用本机地址，例如 http://192.168.1.10:8080。</template>
      <template v-else-if="!urlFilled">未连接服务器：出图不受影响，记录保存在本机，填写地址和密钥后自动上传。</template>
      <template v-else-if="testing">正在测试连接…</template>
      <span v-else-if="verdict" class="connection-state" :class="verdict.ok ? 'ok' : 'bad'">测试结果：{{ verdict.message }}</span>
      <template v-else-if="changed || guided">当前配置尚未测试</template>
      <template v-else>服务器：<span class="connection-state" :class="serverOk ? 'ok' : 'bad'">{{ serverOk ? '可连接' : '连不上' }}</span></template>
    </div>
  </div>
  <div class="field">
    <label for="account-key">连接密钥（API Key）<span class="opt">（填写服务器地址后必填）</span></label>
    <div class="secret-wrap">
      <input id="account-key" v-model="form.api_key" :type="showKey ? 'text' : 'password'" aria-label="连接密钥（API Key）" data-focus-field="api_key" autocomplete="new-password" spellcheck="false" placeholder="向主管索取" :class="{ 'input-error': keyInvalid }" :aria-invalid="keyInvalid" aria-describedby="account-key-hint" />
      <button type="button" class="sec-btn" :title="showKey ? '隐藏密钥' : '显示密钥'" :aria-label="showKey ? '隐藏密钥' : '显示密钥'" @click="showKey = !showKey">
        <svg v-if="!showKey" viewBox="0 0 16 16" width="14" height="14">
          <path d="M1.5 8S3.8 3.8 8 3.8 14.5 8 14.5 8 12.2 12.2 8 12.2 1.5 8 1.5 8z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" />
          <circle cx="8" cy="8" r="1.8" fill="none" stroke="currentColor" stroke-width="1.3" />
        </svg>
        <svg v-else viewBox="0 0 16 16" width="14" height="14">
          <path d="M2.5 2.5l11 11" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
          <path d="M1.5 8S3.8 3.8 8 3.8c1.2 0 2.2.3 3.1.8M14.5 8s-.8 1.4-2.1 2.6M6 6.2A3.4 3.4 0 0 0 8 11.8a3.3 3.3 0 0 0 1.9-.6" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
        </svg>
      </button>
    </div>
    <div id="account-key-hint" class="hint" :class="{ error: keyInvalid }">
      <template v-if="keyInvalid">请填写连接密钥（向主管索取）。</template>
      全公司共用此密钥。持有密钥可读取所有员工的记录，请勿外传。人员离职或怀疑泄露时，请联系主管立即更换并重新发放。
    </div>
  </div>
  </form>
</template>
