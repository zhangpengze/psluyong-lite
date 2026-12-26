<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Check, X } from 'lucide-vue-next'
import { api, type ClientConfig } from '../api/sidecar'
import { isServerUrlConfigured, validBackup, validOutput } from '../utils/validate'
import AccountTab from './settings/AccountTab.vue'
import StorageTab from './settings/StorageTab.vue'

const props = defineProps<{
  form: ClientConfig
  templateCount: number
  saving: boolean
  templatesLoaded?: boolean
  templateError?: string
  templateWarning?: string
}>()
const emit = defineEmits<{ finish: [psReady: boolean]; skip: [] }>()
const steps = ['员工与服务器', '保存与备份', '环境检查']
const step = ref(0)
const working = ref(false)
const busy = computed(() => working.value || props.saving)
const account = ref<InstanceType<typeof AccountTab>>()
const body = ref<HTMLElement>()
const error = ref('')
const invalid = ref('')
const checks = ref<{ name: string; ok: boolean; message: string }[]>([])
const directoriesReady = computed(() => ['目录', ...(props.form.backup_enabled ? ['备份目录'] : [])]
  .every(name => checks.value.some(c => c.name === name && c.ok)))
const psReady = computed(() => checks.value.some(c => c.name === 'Photoshop' && c.ok))
const verified = computed(() => directoriesReady.value && psReady.value && checks.value.every(c => c.ok))
const templateSummary = computed(() => {
  if (props.templateError) return `期刊列表加载失败：${props.templateError}。保存后可在模板页重试。`
  if (props.templateWarning) return `${props.templateWarning}。保存后可在模板页重新检查。`
  if (props.templateCount) return `已发现 ${props.templateCount} 个模板，保存后可核对模板。`
  if (props.templatesLoaded) return '还没有期刊模板。保存后请在模板页导入 PSD，再开始生成。'
  return '保存后请核对期刊模板是否已就绪。'
})
const finishLabel = computed(() => {
  if (props.saving) return '保存中…'
  if (!verified.value) return '仅保存设置'
  if (props.templateCount) return '保存并查看模板'
  if (props.templatesLoaded && !props.templateError) return '保存并导入模板'
  return '保存并核对模板'
})

function go(n: number) {
  step.value = n
  invalid.value = error.value = ''
  checks.value = []
  nextTick(() => {
    if (body.value) body.value.scrollTop = 0
    body.value?.querySelector<HTMLInputElement>('input')?.focus()
  })
}
function reject(field: string, message: string) {
  invalid.value = field
  error.value = message
  nextTick(() => body.value?.querySelector<HTMLElement>('[data-focus-field="' + field + '"]')?.focus())
}
// 轮询带回的配置变动也会让上一次检查失效。
const accountKey = computed(() => [props.form.employee_name, props.form.server_url, props.form.api_key].join('\n'))
const paths = computed(() => ({
  ps_path: props.form.ps_path.trim(), output_dir: props.form.output_dir.trim(),
  backup_enabled: props.form.backup_enabled, backup_dir: props.form.backup_dir.trim(),
}))
let revision = 0
watch(accountKey, () => {
  revision++
  if (step.value) go(0)
  else if (invalid.value || error.value) invalid.value = error.value = ''
}, { flush: 'sync' })
watch(paths, () => {
  revision++
  if (step.value === 2) go(1)
  else if (step.value === 1 && (invalid.value || error.value)) invalid.value = error.value = ''
}, { flush: 'sync' })

async function proceed() {
  if (busy.value) return
  const f = props.form
  error.value = invalid.value = ''
  const current = revision
  if (step.value === 0) {
    if (!f.employee_name.trim()) return reject('employee_name', '请填写员工姓名')
    // 服务器连接可跳过：留空 = 先本机使用，出图不受影响，之后在设置里补配
    const url = f.server_url.trim().replace(/\/+$/, '')
    const localOnly = !url || url === 'http://127.0.0.1:8080'
    if (localOnly) {
      f.server_url = ''
      go(1)
      return
    }
    if (!isServerUrlConfigured(f.server_url)) return reject('server_url', '服务器地址需以 http:// 开头且不能用本机地址；仅本机使用请留空')
    if (!f.api_key.trim()) return reject('api_key', '填写了服务器地址就需要连接密钥（向主管索取）')
    working.value = true
    try {
      if (await account.value?.testConnection() && current === revision) go(1)
    } finally { working.value = false }
    return
  }
  if (!validOutput(f.output_dir)) return reject('output_dir', '请填写完整的成品保存目录')
  if (!validBackup(f)) return reject('backup_dir', '请另选一个完整的备份目录')
  go(2)
  working.value = true
  try {
    const result = await api.checkEnvironment({ scope: 'local', paths: paths.value })
    if (revision !== current) return
    if (!result.ok || !result.checks?.length) throw new Error(result.error || '未收到检查结果，请重新检查')
    checks.value = result.checks
    if (!directoriesReady.value) error.value = '请返回上一步修正目录，或排除故障后重新检查。'
    else if (!verified.value) error.value = '环境尚未就绪。可以重新检查，或先保存设置，再到高级设置处理。'
  } catch (e) {
    if (current === revision) error.value = e instanceof Error ? e.message : '检查失败，请重试'
  } finally { working.value = false }
}
</script>

<template>
  <section class="first-run-wizard" aria-labelledby="wizard-title">
    <header class="wizard-head">
      <strong id="wizard-title">新手引导</strong>
      <ol aria-label="配置进度">
        <li v-for="(label, i) in steps" :key="label" :aria-current="i === step ? 'step' : undefined">
          <span>{{ i + 1 }}</span>{{ label }}
        </li>
      </ol>
    </header>
    <div ref="body" class="wizard-body">
      <fieldset :disabled="busy">
        <AccountTab v-if="step === 0" ref="account" :form="form" :saved="null" :server-ok="false"
          :invalid-field="invalid" guided @submit="proceed" />
        <template v-else-if="step === 1">
          <StorageTab :form="form" :invalid-field="invalid" />
          <p class="hint">下一步会检查目录写入权限并尝试连接 Photoshop，可能启动该软件。不会出图或投稿。</p>
        </template>
        <template v-else>
          <h2 role="status">{{ working ? '正在检查目录和 Photoshop…' : verified ? '本机环境检查通过' : '请核对检查结果' }}</h2>
          <div v-for="row in checks" :key="row.name" class="check-row" :class="{ bad: !row.ok }">
            <component :is="row.ok ? Check : X" :size="16" /><strong>{{ row.name }}</strong><span>{{ row.message }}</span>
          </div>
          <p v-if="!working" class="hint" :class="{ error: !!templateError }">{{ templateSummary }}</p>
        </template>
      </fieldset>
    </div>
    <p v-if="error" class="wizard-error" role="alert">{{ error }}</p>
    <footer class="wizard-foot">
      <button class="link" type="button" :disabled="busy" @click="emit('skip')">返回设置</button>
      <button v-if="step" class="btn ghost sm" type="button" :disabled="busy" @click="go(step - 1)">上一步</button>
      <button v-if="!verified" class="btn sm" type="button" :disabled="busy" @click="proceed">
        {{ working ? step ? '检查中…' : '连接中…' : ['下一步（未填服务器则本机使用）', '检查电脑环境', '重新检查'][step] }}
      </button>
      <button v-if="step === 2 && directoriesReady" class="btn sm" :class="{ ghost: !verified }" type="button"
        :disabled="busy" @click="emit('finish', verified)">{{ finishLabel }}</button>
    </footer>
  </section>
</template>

<style scoped>
.first-run-wizard { display: flex; flex-direction: column; flex: 1; min-height: 0; background: var(--surface-solid); color: var(--text) }
.wizard-head, .wizard-foot, ol, li, .check-row { display: flex; align-items: center; gap: 10px }
.wizard-head, .wizard-foot { flex: none; padding: 14px 20px }
.wizard-head { border-bottom: 1px solid var(--border); justify-content: space-between }
.wizard-head strong, h2 { font-size: 16px }
ol { list-style: none; margin: 0; padding: 0; color: var(--muted); font-size: 12px }
li { gap: 5px }
li span { display: grid; place-items: center; border-radius: 50%; width: 21px; height: 21px; background: var(--fill) }
li[aria-current] { color: var(--primary); font-weight: 600 }
li[aria-current] span { color: var(--on-primary); background: var(--primary) }
.wizard-body { flex: 1; min-height: 0; overflow: auto; padding: 18px 24px }
fieldset { min-width: 0; padding: 0; border: 0; margin: 0 }
.check-row { padding: 14px 0; border-bottom: 1px solid var(--border); color: var(--ok) }
.check-row span { color: var(--text); overflow-wrap: anywhere; flex: 1 }
.bad, .wizard-error { color: var(--err) }
.wizard-error { font-size: 13px; padding: 8px 20px; overflow-wrap: anywhere; max-height: 20vh; overflow: auto }
.wizard-foot { border-top: 1px solid var(--border); flex-wrap: wrap }
.wizard-foot .link { margin-right: auto }
.wizard-foot .btn { width: auto }
</style>
