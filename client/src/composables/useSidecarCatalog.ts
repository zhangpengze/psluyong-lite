import { ref } from 'vue'
import { api, type TemplateItem } from '../api/sidecar'

export function useSidecarCatalog() {
  let templatesSeq = 0
  let dictsSeq = 0
  const templateError = ref('')
  const templateWarning = ref('')
  const templateDir = ref('')
  const templates = ref<TemplateItem[]>([])
  const allTemplates = ref<TemplateItem[]>([])
  const templatesLoaded = ref(false)
  const partners = ref<string[]>([])
  async function refreshTemplates() {
    const seq = ++templatesSeq
    try {
      const res = await api.visibleTemplates()
      if (seq !== templatesSeq) return
      if (!res.ok) throw new Error(res.error || '获取期刊列表失败')
      templateDir.value = res.template_dir || ''
      templates.value = res.items
      templatesLoaded.value = true
      templateError.value = ''
      templateWarning.value = res.warning || ''
    } catch (e) {
      if (seq === templatesSeq) {
        templateWarning.value = ''
        templateError.value = e instanceof Error ? e.message : '获取期刊列表失败'
      }
    }
  }

  async function refreshAllTemplates() {
    try {
      const res = await api.templates()
      if (res.ok) allTemplates.value = res.items
    } catch {
      // 设置页保留前一次完整目录，主界面可见列表不受影响。
    }
  }

  async function refreshDicts() {
    const seq = ++dictsSeq
    try {
      const res = await api.dicts()
      if (seq !== dictsSeq || !res.ok) return
      partners.value = res.grouped?.partner ?? []
    } catch {
      // 刷新失败保留上一次成功名单，不能把主窗的合作代理下拉清空。
    }
  }

  return { templates, allTemplates, templateDir, templatesLoaded, partners, templateError, templateWarning,
    refreshTemplates, refreshAllTemplates, refreshDicts }
}
