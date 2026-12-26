/**
 * 投稿表单草稿与「上次组合」记忆（composable）
 *
 * 两件同源的事：员工关掉软件再回来，表单要能接着填（localStorage 草稿）；
 * 没有草稿时只记住模板与合作代理，不沿用上一份稿件的作者。
 * 字段本身由 RecordForm 持有，这里只负责读写与提示。
 */

import { nextTick, onMounted, ref, watch, type Ref } from 'vue'
import type { ClientConfig, TemplateItem } from '../api/sidecar'
import { useDraft } from './useDraft'
import { useToast } from './useToast'

interface RecordDraftOptions {
  templateId: Ref<string>
  partner: Ref<string>
  author: Ref<string>
  title: Ref<string>
  config: () => ClientConfig | null
  templates: () => TemplateItem[]
  /** 模板列表是否已成功加载：未加载时不能把空列表当成"模板已全部删除" */
  templatesLoaded: () => boolean | undefined
  /** 把焦点送回作者框（打开就能打字，少一次点击） */
  focusAuthor: () => void
}

export function useRecordDraft(opts: RecordDraftOptions) {
  const { toast } = useToast()
  /** 上次记住/当前选中的模板已不在列表里：提示一次，不静默清空让员工摸不着头脑 */
  const templateMissing = ref(false)
  const requireExplicitChoice = ref(false)

  const cfg = opts.config()
  const owner = cfg?.employee_name?.trim()
  const name = owner ? `record.${JSON.stringify([cfg?.server_url, owner])}` : 'record'
  const inheritedPartner = ref(false)
  const draft = useDraft(name, () => ({
    template_id: opts.templateId.value,
    partner: opts.partner.value,
    author: opts.author.value,
    title: opts.title.value,
    require_choice: requireExplicitChoice.value,
  }))
  // 先恢复草稿，再校验异步到达的模板。不能用上次成功导出的模板替换草稿模板。
  const saved = draft.load()
  const hasDraft = !!(saved && typeof saved.author === 'string' && typeof saved.title === 'string'
    && (saved.author.trim() || saved.title.trim()))
  if (saved) {
    if (hasDraft) {
      opts.author.value = saved.author
      opts.title.value = saved.title
    }
    opts.partner.value = typeof saved.partner === 'string' ? saved.partner : ''
    opts.templateId.value = typeof saved.template_id === 'string' ? saved.template_id : ''
    requireExplicitChoice.value = saved.require_choice === true
    templateMissing.value = requireExplicitChoice.value
  }

  // 记住上次用的模板与合作代理，第二次生成不用重新选
  let hydrated = false
  watch(
    () => opts.config(),
    (cfg) => {
      if (!cfg || hydrated || hasDraft) return
      hydrated = true
      if (!opts.templateId.value && !requireExplicitChoice.value && cfg.last_template_id) opts.templateId.value = cfg.last_template_id
      if (!saved && cfg.last_partner) {
        opts.partner.value = cfg.last_partner
        inheritedPartner.value = true
      }
    },
    { immediate: true },
  )

  watch(
    // last_template_id 也列入依赖：配置比模板列表晚到时，要重新校验这次自动选择
    () => [opts.templates(), opts.templatesLoaded(), opts.config()?.last_template_id] as const,
    ([list, loaded]) => {
      // 列表已经有内容就不必再等 loaded 标志（旧测试/局部调用可能不传它）；
      // 只有"空列表 + 尚未加载成功"才必须等，不能把加载中误判成模板被删光。
      if (loaded === false && list.length === 0) return
      const current = opts.templateId.value
      if (!current && requireExplicitChoice.value) return
      if (current && list.some(
        (t) => t.id === current && t.show !== false && (t.journal === undefined || !!t.journal),
      )) {
        templateMissing.value = false
        return
      }
      // 列表刷新/模板被删除后，旧 ID 不能继续留在 <select> 里：浏览器会显示
      // 空白，而提交逻辑若只判断"非空"，员工填完所有内容才会收到模板错误。
      if (current) {
        templateMissing.value = true
        requireExplicitChoice.value = !!(opts.author.value.trim() || opts.title.value.trim())
      }
      const eligible = list.filter(
        (t) => t.show !== false && (t.journal === undefined || !!t.journal),
      )
      opts.templateId.value = !requireExplicitChoice.value && eligible.length === 1 ? eligible[0].id : ''
    },
    { immediate: true },
  )

  function onTemplateChange() {
    requireExplicitChoice.value = false
    templateMissing.value = false
  }

  function onRefill() {
    inheritedPartner.value = false
    requireExplicitChoice.value = !opts.templateId.value
    templateMissing.value = requireExplicitChoice.value
  }

  /**
   * 草稿恢复提示只在「本次运行」弹一次。
   * 切标签会让本组件卸载重挂，每次都弹等于噪音（草稿内容本来就在框里看得见）。
   */
  const DRAFT_TOAST_KEY = 'psluyong-lite.draft-toast-shown'

  function notifyDraftRestored() {
    try {
      if (sessionStorage.getItem(DRAFT_TOAST_KEY) === '1') return
      sessionStorage.setItem(DRAFT_TOAST_KEY, '1')
    } catch {
      /* 存储不可用时退回每次提示，不影响功能 */
    }
    toast('已恢复上次未提交的草稿', 'info')
  }

  onMounted(() => {
    if (hasDraft) notifyDraftRestored()
    // 没有作者可带出时直接聚焦作者框
    if (!opts.author.value) nextTick(() => opts.focusAuthor())
  })

  return { clearDraft: draft.clear, inheritedPartner, templateMissing, onTemplateChange, onRefill }
}
