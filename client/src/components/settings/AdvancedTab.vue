<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, type ClientConfig, type PsInfo } from '../../api/sidecar'
import { hasTauri, pickFolder, pickPhotoshop } from '../../api/windowCtl'
import { useToast } from '../../composables/useToast'
import { copyText } from '../../utils/clipboard'
import { errorToastText } from '../../utils/errorText'
import { isWinAbsPath } from '../../utils/validate'
import { PRODUCT_NAME } from '../../constants'
import AppIcon from '../AppIcon.vue'
import { useConfirm } from '../../composables/useConfirm'
import { Stethoscope } from 'lucide-vue-next'

/**
 * 设置 · 高级分组：Photoshop 路径（含重新识别）、模板目录、
 * 占位文字、诊断信息。
 */
const props = defineProps<{
  form: ClientConfig
  dirty?: boolean
  /** 本机 Photoshop 的识别结果（由外壳的 /status 轮询带下来，不重复请求） */
  ps: PsInfo | null
  /** 外壳挂载时拉一次的诊断信息 */
  diag: { version: string; log_dir: string; machine: string; platform: string } | null
  templateCount: number
  /** 保存校验失败的路径字段 */
  invalidField?: string
}>()

const { toast } = useToast()
const { confirm } = useConfirm()
const checking = ref(false)
const checks = ref<Awaited<ReturnType<typeof api.checkEnvironment>>['checks']>([])
let revision = 0
watch(() => [props.dirty, props.templateCount, props.ps?.path, props.form.server_url, props.form.api_key,
  props.form.output_dir, props.form.backup_enabled, props.form.backup_dir, props.form.template_dir, props.form.ps_path, props.form.author_placeholder,
  props.form.title_placeholder, props.form.ps_progid], () => { revision++; checks.value = [] })
async function checkEnvironment() {
  if (checking.value || props.dirty) return
  checking.value = true
  try {
    if (!await confirm({
      title: '检测生成环境？', message: '将验证已保存的配置，可能会启动 Photoshop，不会生成图片或提交记录。',
      confirmText: '开始检测',
    }) || props.dirty) return
    const version = revision
    checks.value = []
    const res = await api.checkEnvironment()
    if (!res.ok) throw new Error(res.error || '检测失败')
    if (version === revision) checks.value = res.checks
  } catch (e) {
    flash(e instanceof Error ? e.message : '环境检测失败', 'error')
  } finally { checking.value = false }
}
const appVersion = __APP_VERSION__

function flash(text: string, type: 'success' | 'warning' | 'error' = 'success') {
  // error 走两层文案：摘要在前，后端原文（含错误码/路径）在后，可选中复制
  toast(type === 'error' ? errorToastText(text) : text, type)
}

/** 「重新识别」：装完/换版本 PS 后点一下，不用重启软件 */
const detecting = ref(false)
/** 刚识别出来的结果：优先于外壳轮询带下来的 props.ps，
 *  否则点完"重新识别"要等最多 60 秒的下一次轮询，面板才肯变。 */
const psLocal = ref<PsInfo | null>(null)
const psShown = computed(() => psLocal.value ?? props.ps)
watch(
  () => props.ps,
  () => {
    // 外壳轮到了新结果就以外壳为准，避免本地那份盖掉更新的配置
    psLocal.value = null
  },
)

async function redetect() {
  if (detecting.value) return
  detecting.value = true
  try {
    const res = await api.detectPs()
    if (res.ok) psLocal.value = res.ps
    if (res.ok && res.ps.found) flash(`已识别到：${res.ps.path}`, 'success')
    else if (res.ok) flash('仍未识别到 Photoshop，请确认已安装', 'warning')
    else flash('识别失败，请重试', 'error')
  } catch {
    flash('识别失败，请重试', 'error')
  } finally {
    detecting.value = false
  }
}

/** 正在弹「选择文件夹」对话框的字段：防止连点弹出两个框 */
const picking = ref<'' | 'template_dir' | 'ps_path'>('')

/** 可钉住的版本：本机识别到 ≥2 个安装时才提供选择（单版本机器不多一个控件）。
 *  没有版本专属 COM 登记的安装（绿色版）钉不住，不进选项。 */
const psChoices = computed(() =>
  (psShown.value?.installs ?? []).filter(item => !!item.progid),
)
const showVersionPicker = computed(() => psChoices.value.length >= 2)
/** 选中的版本已不在本机（被卸载/登记丢失）：如实提示，生成会回落自动识别 */
const pinnedMissing = computed(() =>
  !!props.form.ps_progid && !psChoices.value.some(item => item.progid === props.form.ps_progid),
)
function choiceLabel(item: { label: string; version: string; path: string }) {
  const drive = item.path.slice(0, 2)
  return item.version ? `${item.label}（${item.version} · ${drive}）` : `${item.label}（${drive}）`
}

async function choosePhotoshop() {
  if (picking.value) return
  picking.value = 'ps_path'
  try {
    const file = await pickPhotoshop()
    if (file) props.form.ps_path = file
  } catch {
    flash('请从 Photoshop 安装目录中选择 Photoshop.exe', 'error')
  } finally {
    picking.value = ''
  }
}

/**
 * 系统「选择文件夹」：选完直接回填输入框。
 * 取消（返回 null）就什么都不改；标脏和保存仍走原来的逻辑。
 */
async function chooseDir(field: 'template_dir') {
  if (!hasTauri()) {
    flash('请在桌面客户端里选择文件夹', 'warning')
    return
  }
  if (picking.value) return
  picking.value = field
  try {
    const dir = await pickFolder(
      '选择模板目录',
      props.form[field],
    )
    if (dir) props.form[field] = dir
  } catch {
    flash('无法打开文件夹选择窗口，请手动填写完整路径', 'error')
  } finally {
    picking.value = ''
  }
}

/** 路径字段必须是完整路径（规则在 utils/validate，保存前的拦截同用一份） */
const templateDirOk = computed(() => isWinAbsPath(props.form.template_dir))
const psPathOk = computed(() => isWinAbsPath(props.form.ps_path))
const templateDirInvalid = computed(() => props.invalidField === 'template_dir' && !templateDirOk.value)
const psPathInvalid = computed(() => props.invalidField === 'ps_path' && !psPathOk.value)
/** 员工报障用的诊断文本：一次复制，主管不用再来回问环境 */
async function copyDiag() {
  const lines = [
    `${PRODUCT_NAME} 客户端 v${appVersion} / 本地服务 v${props.diag?.version ?? '—'}`,
    `机器：${props.diag?.machine || '—'}`,
    `系统：${props.diag?.platform || '—'}`,
    `姓名：${props.form.employee_name || '(未设置)'}`,
    `服务器：${props.form.server_url || '(未设置)'}`,
    `PSD 模板：${props.templateCount} 个`,
    `日志：${props.diag?.log_dir || '—'}`,
  ]
  const ok = await copyText(lines.join('\n'))
  flash(ok ? '诊断信息已复制，可直接发给主管' : '复制失败，请手动截图', ok ? 'success' : 'error')
}

const logsBusy = ref(false)
async function openLogs() {
  if (logsBusy.value) return
  logsBusy.value = true
  try {
    const res = await api.openLogs()
    if (!res.ok) flash(res.error || '打开日志目录失败', 'error')
  } catch (e) {
    flash(e instanceof Error ? e.message : '打开日志目录失败', 'error')
  } finally {
    logsBusy.value = false
  }
}

/**
 * 导出诊断包：把日志、配置（已抹掉 Key）、最近几次生成的现场打成一个 zip。
 * 「复制诊断信息」只有 7 行，遇到"配置全空/界面全 500"时员工给不出任何有用东西。
 */
const diagBusy = ref(false)
async function saveDiagBundle() {
  if (diagBusy.value) return
  diagBusy.value = true
  try {
    const res = await api.saveDiagnostics()
    if (res.ok) flash('诊断包已导出到 diagnostics 文件夹，请把它发给主管', 'success')
    else flash(res.error || '生成诊断包失败', 'error')
  } catch (e) {
    flash(e instanceof Error ? e.message : '生成诊断包失败', 'error')
  } finally {
    diagBusy.value = false
  }
}
</script>

<template>
  <div class="field">
    <div class="row center">
      <button class="btn sm" type="button" :disabled="checking || dirty" @click="checkEnvironment">
        <Stethoscope :size="14" />{{ checking ? '检测中…' : '检测生成环境' }}
      </button>
      <span class="hint" role="status">{{ dirty ? '请先保存设置' : checking ? '正在验证配置和 Photoshop 连接…' :
        checks.length ? `已通过 ${checks.filter(c => c.ok).length}/${checks.length}` : 'Photoshop 自动化尚未验证' }}</span>
    </div>
    <div v-for="row in checks" :key="row.name" class="hint" :class="{ error: !row.ok }">
      <b>{{ row.name }}</b>：{{ row.message }}
    </div>
  </div>
  <div class="field">
    <label for="advanced-ps-path">Photoshop 路径</label>
    <div class="row center">
      <input id="advanced-ps-path" v-model="form.ps_path" type="text" spellcheck="false" autocomplete="off" aria-label="Photoshop 路径" data-focus-field="ps_path" placeholder="留空＝自动识别（推荐）" :class="{ 'input-error': psPathInvalid }" :aria-invalid="psPathInvalid" />
      <button v-if="hasTauri()" type="button" class="btn ghost sm input-action-btn" :disabled="!!picking" @click="choosePhotoshop">选择…</button>
    </div>
    <div v-if="psPathInvalid" class="hint error">不是完整路径，应以盘符（如 C:\）开头</div>
    <div v-else-if="psShown" class="ps-detect" :class="{ bad: !psShown.found }">
      <div class="pd-line">
        <svg v-if="psShown.found" class="pd-ico ok" viewBox="0 0 16 16" width="12" height="12">
          <circle cx="8" cy="8" r="6.4" fill="none" stroke="currentColor" stroke-width="1.4" />
          <path d="M5.2 8.3l2 2 3.6-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <AppIcon v-else class="pd-ico no" name="alert-tight" :size="12" />
        <b>{{ psShown.found ? '已找到程序' : '未识别到 Photoshop' }}</b>
        <!-- 来源和版本并到状态行：高级标签本来就快装不下了，能省一行是一行 -->
        <span v-if="psShown.found" class="pd-ver">
          <template v-if="psShown.version">版本 {{ psShown.version }} · </template>{{ psShown.source_label }}
        </span>
        <button type="button"
          class="range-chip"
          :disabled="detecting"
          :title="psShown.found ? '换版本或重装 Photoshop 后点这里' : '装好 Photoshop 后再试一次'"
          @click="redetect"
        >
          {{ detecting ? '识别中…' : '重新识别' }}
        </button>
      </div>
      <div v-if="psShown.found" class="pd-path" :title="psShown.path">{{ psShown.path }}</div>
      <!-- 识别不到时才需要指路：认出来了还唠叨"任意版本都能认"是噪音 -->
      <div v-else class="hint">请先安装 Photoshop；装完仍识别不到再手动填上面的路径</div>
      <div v-if="psShown.override_missing" class="hint error">
        你手动填写的路径不存在，当前用的是自动识别结果
      </div>
    </div>
    <div v-else class="hint">正在识别本机的 Photoshop…</div>
  </div>
  <div v-if="showVersionPicker" class="field">
    <label for="advanced-ps-version">使用版本</label>
    <select id="advanced-ps-version" v-model="form.ps_progid" aria-label="使用版本" data-focus-field="ps_progid">
      <option value="">自动（最高版本）</option>
      <option v-for="item in psChoices" :key="item.progid" :value="item.progid">
        {{ choiceLabel(item) }}
      </option>
    </select>
    <div v-if="pinnedMissing" class="hint error">
      你选定的版本已不在本机，生成会改用自动识别；请重新选择或改回「自动」
    </div>
    <div v-else class="hint">本机装了多个 Photoshop 时才需要选；生成会连接选定的这一版</div>
  </div>
  <div class="field">
    <label for="advanced-template-dir">模板目录</label>
    <div class="hint">成品保存目录和自动备份请在「设置 → 保存与备份」中管理。</div>
    <div class="row center">
      <input id="advanced-template-dir" v-model="form.template_dir" type="text" spellcheck="false" autocomplete="off" aria-label="模板目录" data-focus-field="template_dir" placeholder="留空则用默认目录" :class="{ 'input-error': templateDirInvalid }" :aria-invalid="templateDirInvalid" />
      <button type="button" class="btn ghost sm input-action-btn" :disabled="picking === 'template_dir'" @click="chooseDir('template_dir')">
        {{ picking === 'template_dir' ? '选择中…' : '选择…' }}
      </button>
    </div>
    <div v-if="templateDirInvalid" class="hint error">不是完整路径，应以盘符（如 D:\）开头</div>
    <div v-else class="hint">一般不用改；要放共享盘统一更新时再改</div>
  </div>
  <div class="row">
    <div class="field">
      <label for="advanced-author-placeholder">作者占位文字</label>
      <input id="advanced-author-placeholder" data-focus-field="author_placeholder" v-model="form.author_placeholder" type="text" spellcheck="false" autocomplete="off" aria-label="作者占位文字" :placeholder="'{{作者}}'" />
    </div>
    <div class="field">
      <label for="advanced-title-placeholder">标题占位文字</label>
      <input id="advanced-title-placeholder" v-model="form.title_placeholder" type="text" spellcheck="false" autocomplete="off" aria-label="标题占位文字" :placeholder="'{{标题}}'" />
    </div>
  </div>
  <div class="hint">PS 模板里代表作者/标题的那两段文字，生成时会自动替换</div>

  <div class="diag-row">
    <span class="diag-ver">客户端 v{{ appVersion }} · 本地服务 v{{ diag?.version ?? '—' }}</span>
    <span class="spacer" />
    <button type="button" class="link" @click="copyDiag">复制诊断信息</button>
    <button type="button" class="link" :disabled="diagBusy" @click="saveDiagBundle">{{ diagBusy ? '正在打包…' : '导出诊断包' }}</button>
    <button type="button" class="link" :disabled="logsBusy" @click="openLogs">
      {{ logsBusy ? '正在打开…' : '打开日志文件夹' }}
    </button>
  </div>
</template>
