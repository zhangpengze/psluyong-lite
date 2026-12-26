import { computed, nextTick, reactive, ref, watch, type Ref } from 'vue'
import { api, type ClientConfig } from '../api/sidecar'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import { isServerUrlConfigured, isWinAbsPath, validBackup, validOutput } from '../utils/validate'
import { errorToastText } from '../utils/errorText'
import { AUTO_FOLD } from './useMainMode'

export type Tab = 'account' | 'templates' | 'generate' | 'storage' | 'partners' | 'notice' | 'window' | 'advanced' | 'about'

export function useSettingsForm(
  props: { config: ClientConfig | null },
  tab: Ref<Tab>,
  onSaved: (config: ClientConfig) => void,
) {
  const { toast } = useToast()
  const { confirm } = useConfirm()
  const savedFold = ref(false)
  try { savedFold.value = localStorage.getItem(AUTO_FOLD) === 'true' } catch { /* 存储不可用 */ }
  const autoFold = ref(savedFold.value)

  /**
   * error 类型的 toast 过一道 errorToastText：摘要做第一行、后端原文做第二行。
   * 校验类提示（“请填写连接密钥”）本来就只有一个句子，函数会原样返回，不会被改写。
   */
  function flash(text: string, type: 'success' | 'warning' | 'error' = 'success') {
    toast(type === 'error' ? errorToastText(text) : text, type)
  }

  const form = reactive<ClientConfig>({
    server_url: '',
    api_key: '',
    employee_name: '',
    ps_path: '',
    ps_progid: '',
    output_dir: '',
    backup_enabled: false,
    backup_dir: '',
    jpg_quality: 10,
    auto_clear: true,
    last_template_id: '',
    last_partner: '',
    partners: [],
    template_dir: '',
    author_placeholder: '{{作者}}',
    title_placeholder: '{{标题}}',
    filename_rule: 'author_title',
    always_on_top: false,
    // dock_side 只为让表单凑齐 ClientConfig 的类型而保留在这里：
    // 贴边方向已经不让人选了（拖到哪条屏缘就贴哪条），
    // 这一项是"上次贴到哪边"的运行状态，界面不展示、不参与 dirty、也不保存。
    dock_side: '',
    auto_dock: true,
    close_to_tray: true,
    win_x: -1,
    win_y: -1,
    history_win_x: -1,
    history_win_y: -1,
    settings_win_x: -1,
    settings_win_y: -1,
    theme: 'dark',
    notice_enabled: true,
    notice_position: 'center',
    notice_duration_ms: 3800,
    setup_wizard_done: false,
  })

  /** 名单用「一行一个」的文本框维护，比一堆输入框更适合批量粘贴 */
  const partnersText = ref('')
  /** config 是异步到的：等它到了再按"哪一项没配"决定落在哪一页 */
  let tabDecided = false

  const saving = ref(false)
  const discarding = ref(false)
  /** 本次保存请求发出时的表单快照：响应只规范化这期间没有再被编辑的字段 */
  let saveSnapshot: ClientConfig | null = null
  let partnersSnapshot = ''
  /** 最近一次保存校验失败的字段：内联提示与红框，改正后由子组件自然消失 */
  const invalidField = ref('')

  const nameOk = computed(() => form.employee_name.trim().length > 0)
  // 服务器连接是可选项：不填 = 仅本机使用（记录进离线队列，配置后自动补传）。
  // 但填了就必须填对——半截地址/本机地址保存下去只会制造"永远传不上去"的积压。
  // 出厂默认的本机调试地址视同"没填"：保存时清空，避免记录发向员工自己的电脑
  const LOOPBACK_DEFAULT = 'http://127.0.0.1:8080'
  const urlRaw = computed(() => {
    const raw = form.server_url.trim().replace(/\/+$/, '')
    return raw === LOOPBACK_DEFAULT ? '' : raw
  })
  const urlOk = computed(() => !urlRaw.value || isServerUrlConfigured(form.server_url))
  const keyOk = computed(() => !urlRaw.value || form.api_key.trim().length > 0)

  /** 路径字段的完整路径判定与保存前拦截共用 utils/validate 的同一份规则 */
  const outputDirOk = computed(() => validOutput(form.output_dir))
  const backupDirOk = computed(() => validBackup(form))
  const partnerNames = computed(() => [...new Set(partnersText.value.split('\n').map(s => s.trim()).filter(Boolean))])
  const templateDirOk = computed(() => isWinAbsPath(form.template_dir))
  const psPathOk = computed(() => isWinAbsPath(form.ps_path))

  /** 有未保存的改动时按钮高亮，Ctrl+S 直接存 */
  const dirty = computed(
    () =>
      !!props.config &&
      (autoFold.value !== savedFold.value ||
        form.server_url !== props.config.server_url ||
        form.api_key !== props.config.api_key ||
        form.employee_name !== props.config.employee_name ||
        form.ps_path !== props.config.ps_path ||
        (form.ps_progid ?? '') !== (props.config.ps_progid ?? '') ||
        form.output_dir !== props.config.output_dir ||
        form.backup_enabled !== (props.config.backup_enabled ?? false) ||
        form.backup_dir !== (props.config.backup_dir ?? '') ||
        Number(form.jpg_quality) !== props.config.jpg_quality ||
        form.auto_clear !== props.config.auto_clear ||
        form.template_dir !== props.config.template_dir ||
        form.author_placeholder !== props.config.author_placeholder ||
        form.title_placeholder !== props.config.title_placeholder ||
        form.filename_rule !== props.config.filename_rule ||
        form.always_on_top !== props.config.always_on_top ||
        form.auto_dock !== props.config.auto_dock ||
        form.close_to_tray !== props.config.close_to_tray ||
        form.theme !== props.config.theme ||
        form.notice_enabled !== (props.config.notice_enabled ?? true) ||
        form.notice_duration_ms !== (props.config.notice_duration_ms ?? 3800) ||
        form.notice_position !== (props.config.notice_position ?? 'center') ||
        partnersText.value !== (props.config.partners ?? []).join('\n')),
  )

  /**
   * 配置变化时同步进表单。
   * 首次填充必须做（config 是异步到的，早于它时表单只有默认值）；
   * 之后若员工已有未保存改动，就不能再覆盖——切主题、别处保存配置都会换掉
   * config 对象，覆盖等于把刚填的内容抹掉（页面被 keep-alive 缓存后更明显）。
   */
  watch(
    () => props.config,
    (cfg, previous) => {
      if (!cfg) return
      // dirty 已经是相对新配置的差异。只有对比上一次配置才能识别本地编辑。
      for (const key of Object.keys(cfg) as (keyof ClientConfig)[]) {
        if (!previous || key === 'partners' || Object.is(form[key], previous[key])) {
          ;(form as Record<string, unknown>)[key] = cfg[key]
        }
      }
      if (!previous || partnersText.value === (previous.partners ?? []).join('\n')) {
        partnersText.value = (cfg.partners ?? []).join('\n')
      }
      // 第一次拿到配置：缺哪一项就直接停在哪一页，省得员工自己找
      if (!tabDecided) {
        tabDecided = true
        // 服务器连接不拦首屏：只缺姓名才落在连接页，否则直接去看模板
        tab.value = !cfg.employee_name.trim() ? 'account' : 'templates'
      }
    },
    { immediate: true },
  )

  /**
   * 保存前校验：按顺序找第一个不通过的字段，切到对应分组并把焦点落上去。
   * 各输入在子组件里带了 data-focus-field 锚点（见 AccountTab / AdvancedTab）。
   */
  const validations: { ok: () => boolean; field: string; tab: Tab; msg: string }[] = [
    { ok: () => nameOk.value, field: 'employee_name', tab: 'account', msg: '请填写你的姓名，主管后台按姓名统计' },
    { ok: () => urlOk.value, field: 'server_url', tab: 'account', msg: '服务器地址需以 http:// 开头且不能用本机地址；仅本机使用请留空' },
    { ok: () => keyOk.value, field: 'api_key', tab: 'account', msg: '填写了服务器地址就需要连接密钥（向主管索取）' },
    { ok: () => outputDirOk.value, field: 'output_dir', tab: 'storage', msg: '成品保存目录不是完整路径，应以盘符（如 D:\\）开头' },
    { ok: () => backupDirOk.value, field: 'backup_dir', tab: 'storage', msg: '备份目录必须是完整路径，且不能与成品保存目录相同' },
    { ok: () => partnerNames.value.length <= 200 && partnerNames.value.every(name => name.length <= 100),
      field: 'partners', tab: 'partners', msg: '最多保存 200 个合作代理，每个名称最多 100 字' },
    { ok: () => templateDirOk.value, field: 'template_dir', tab: 'advanced', msg: '模板目录不是完整路径，应以盘符（如 D:\\）开头' },
    { ok: () => psPathOk.value, field: 'ps_path', tab: 'advanced', msg: 'Photoshop 路径不是完整路径，应以盘符（如 C:\\）开头' },
    { ok: () => {
      const a = form.author_placeholder.trim(), t = form.title_placeholder.trim()
      return !!a && !!t && !a.includes(t) && !t.includes(a)
    }, field: 'author_placeholder', tab: 'advanced', msg: '请填写两组占位文字，不能相同或互相包含' },
  ]

  function focusFirstError(field: string) {
    nextTick(() => {
      const el = document.querySelector<HTMLElement>(`[data-focus-field="${field}"]`)
      el?.focus()
      el?.scrollIntoView({ block: 'center' })
    })
  }

  async function discardChanges() {
    if (saving.value || discarding.value || !props.config) return
    discarding.value = true
    try {
      if (!await confirm({
        title: '撤销未保存的修改？', danger: true,
        message: '所有分组将恢复为上次保存的设置。已上传或删除的模板不受影响。',
        confirmText: '撤销修改',
        cancelText: '继续编辑',
      })) return
      Object.assign(form, { notice_enabled: true, notice_duration_ms: 3800, notice_position: 'center' }, props.config)
      autoFold.value = savedFold.value
      partnersText.value = (props.config.partners ?? []).join('\n')
      invalidField.value = ''
    } finally {
      discarding.value = false
    }
  }

  async function save() {
    // 防重入：Ctrl+S 连按、或按钮点击与快捷键同时触发时，别并发保存（后者会覆盖前者）
    if (saving.value) return
    for (const v of validations) {
      if (!v.ok()) {
        invalidField.value = v.field
        flash(v.msg, 'error')
        tab.value = v.tab
        focusFirstError(v.field)
        return
      }
    }
    invalidField.value = ''

    saving.value = true
    const foldSnapshot = autoFold.value
    saveSnapshot = { ...form }
    partnersSnapshot = partnersText.value
    try {
      const old = props.config
      // 出厂回环地址视同"没填"，新旧两侧用同一口径比较，避免清空默认值被当成换服务器
      const normalizeUrl = (u: string) => {
        const raw = u.trim().replace(/\/+$/, '')
        return raw === LOOPBACK_DEFAULT ? '' : raw
      }
      if (old?.employee_name && (old.employee_name !== form.employee_name.trim() ||
        normalizeUrl(old.server_url) !== urlRaw.value)) {
        const status = await api.status()
        const count = status.pending + status.dead + (status.unsynced ?? 0)
        if (count && !await confirm({ title: '切换员工或服务器？',
          message: `当前还有 ${count} 条记录未完成。切换后将保留在本机，需切回原员工和服务器处理。`,
          confirmText: '仍然切换' })) return
        const snapshot = saveSnapshot
        if (partnersText.value !== partnersSnapshot || autoFold.value !== foldSnapshot ||
          (Object.keys(snapshot) as (keyof ClientConfig)[]).some(key => !Object.is(form[key], snapshot[key]))) {
          toast('确认期间设置已修改，请核对后重新保存', 'warning')
          return
        }
      }
      const patch: Partial<ClientConfig> = {
        server_url: urlRaw.value,
        api_key: form.api_key.trim(),
        employee_name: form.employee_name.trim(),
        setup_wizard_done: form.setup_wizard_done ?? false,
        ps_path: form.ps_path.trim(),
        ps_progid: (form.ps_progid ?? '').trim(),
        output_dir: form.output_dir.trim(),
        backup_enabled: form.backup_enabled,
        backup_dir: form.backup_dir.trim(),
        jpg_quality: Number(form.jpg_quality),
        auto_clear: form.auto_clear,
        partners: partnerNames.value,
        template_dir: form.template_dir.trim(),
        author_placeholder: form.author_placeholder.trim() || '{{作者}}',
        title_placeholder: form.title_placeholder.trim() || '{{标题}}',
        filename_rule: form.filename_rule,
        always_on_top: form.always_on_top,
        auto_dock: form.auto_dock,
        close_to_tray: form.close_to_tray,
        theme: form.theme,
        notice_enabled: form.notice_enabled,
        notice_position: form.notice_position,
        notice_duration_ms: form.notice_duration_ms,
      }
      // 仅提交实际修改的字段，避免覆盖主窗刚刚切换的主题、置顶或新增的合作代理。
      if (old) {
        for (const key of Object.keys(patch) as (keyof ClientConfig)[]) {
          if (key === 'partners' ? partnersSnapshot === (old.partners ?? []).join('\n')
            : Object.is(saveSnapshot[key], old[key])) delete patch[key]
        }
      }
      const res = await api.saveConfig(patch)
      // 服务端会校验字段范围：不 ok 就不能 emit saved，
      // 否则界面提示"已保存"而实际一个字节都没落盘
      if (!res.ok) {
        flash(res.error || '保存失败', 'error')
        return
      }
      // 服务端会规范化字段（例如去掉服务器地址末尾斜杠）。响应只回填"请求发出后
      // 没有继续编辑"的字段；若员工在保存途中又改了姓名等内容，不能用旧响应覆盖。
      if (saveSnapshot) {
        for (const key of Object.keys(res.config) as (keyof ClientConfig)[]) {
          if (key === 'partners') continue
          if (Object.is(form[key], saveSnapshot[key])) {
            ;(form as Record<string, unknown>)[key] = res.config[key]
          }
        }
      }
      if (partnersText.value === partnersSnapshot) {
        partnersText.value = (res.config.partners ?? []).join('\n')
      }
      invalidField.value = ''
      onSaved(res.config)
      if (foldSnapshot !== savedFold.value) {
        try {
          localStorage.setItem(AUTO_FOLD, String(foldSnapshot))
          savedFold.value = foldSnapshot
        } catch {
          flash('其他设置已保存，自动收纳偏好写入失败', 'warning')
          return true
        }
      }
      flash('已保存')
      return true
    } catch (e) {
      flash(e instanceof Error ? e.message : '保存失败', 'error')
    } finally {
      saving.value = false
    }
  }
  return { form, autoFold, partnersText, invalidField, dirty, saving, discarding, save, discardChanges }
}
