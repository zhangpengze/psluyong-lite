import { onMounted, onUnmounted, type Ref } from 'vue'
import type { HistoryItem, TemplateItem } from '../api/sidecar'
import { broadcastEvent, hasTauri, windowAction } from '../api/windowCtl'
import { useConfirm } from './useConfirm'
import { useToast } from './useToast'

type Refill = Pick<HistoryItem, 'author' | 'title' | 'template_name' | 'partner_name'>
let preview: Refill | null = null
let sendingRefill = false

export async function sendRefill({ author, title, template_name, partner_name }: HistoryItem) {
  if (sendingRefill) return
  sendingRefill = true
  const data = { author, title, template_name, partner_name }
  if (!hasTauri()) {
    preview = data
    location.hash = '#/main'
    sendingRefill = false
    return
  }
  try {
    await windowAction('reveal')
    await broadcastEvent('refill-record', data)
  } catch {
    useToast().toast('无法填写主窗，请检查主窗口', 'error')
  } finally {
    sendingRefill = false
  }
}

export function useRefill(fields: {
  author: Ref<string>; title: Ref<string>; partner: Ref<string>; templateId: Ref<string>
  busy: Ref<boolean>; templates: () => TemplateItem[]; reset: () => void; onRefill: () => void
}) {
  const { toast } = useToast()
  const { confirm, confirmState } = useConfirm()
  let filling = false
  async function fill(data: Refill) {
    if (fields.busy.value || confirmState.value) return toast('请先完成当前操作，再填写主窗', 'warning')
    if (filling) return
    filling = true
    try {
      if (data.author.length > 50 || data.title.length > 100) return toast('记录文字超过长度限制，请手动复制', 'warning')
      if ((fields.title.value || fields.author.value || fields.partner.value) && !await confirm({
        title: '替换当前录入内容？', message: `将在主窗填入「${data.title}」及对应作者、期刊和合作代理。`,
        confirmText: '替换', cancelText: '保留原稿',
      })) return
      if (fields.busy.value) return
      fields.reset()
      fields.author.value = data.author
      fields.title.value = data.title
      fields.partner.value = data.partner_name || ''
      fields.templateId.value = fields.templates().find(t => t.name === data.template_name)?.id || ''
      fields.onRefill()
      document.querySelector<HTMLInputElement>('[aria-label="标题"]')?.focus()
    } finally {
      filling = false
    }
  }
  function receive(e: Event) { void fill((e as CustomEvent<Refill>).detail) }
  onMounted(() => {
    window.addEventListener('refill-record', receive)
    if (preview) {
      void fill(preview)
      preview = null
    }
  })
  onUnmounted(() => window.removeEventListener('refill-record', receive))
}
