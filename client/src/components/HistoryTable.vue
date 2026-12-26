<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { Ellipsis } from 'lucide-vue-next'
import { sendRefill } from '../composables/useRefill'
import HistoryThumbnail from './HistoryThumbnail.vue'
import type { HistoryItem } from '../api/sidecar'
import { formatTimeParts } from '../utils/history'
import { splitErrorText } from '../utils/errorText'
import { useToast } from '../composables/useToast'
import { copyText } from '../utils/clipboard'

/**
 * 按日期分组的记录列表：整张表只有一个表头（sticky 吸顶），
 * 日期组标题变成表内的一行分隔。原来每进一个日期组就重画一次表头，
 * 三组就白花 68px 高度，一屏少看两行。
 */
const props = defineProps<{
  hasMore?: boolean
  groups: { key: string; label: string; list: HistoryItem[] }[]
  dStart: string
  dEnd: string
}>()
const emit = defineEmits<{
  'toggle-day': [key: string]
  view: [item: HistoryItem]
  detail: [item: HistoryItem]
}>()

const { toast } = useToast()
/** 是否正只看这一天 */
function isPickedDay(key: string): boolean {
  return props.dStart === key && props.dEnd === key
}

/** 列表行里的时间：日期、时刻分两行，完整年份不丢，还能给标题让出约 28px */
function fmtShort(iso: string): { date: string; time: string } {
  return formatTimeParts(iso)
}

function errText(it: HistoryItem) {
  return splitErrorText(it.error_message)
}

function ms(processingMs?: number): string {
  return processingMs ? `${(processingMs / 1000).toFixed(1)}s` : '—'
}

const menu = ref<HTMLElement>()
const selected = ref<HistoryItem>()
watch(() => props.groups, () => {
  menu.value?.hidePopover?.()
  selected.value = undefined
})
function showDetail() {
  menu.value?.hidePopover()
  if (selected.value) emit('detail', selected.value)
}
const fields = { title: '标题', author: '作者', image_filename: '文件名' } as const
async function showMenu(e: MouseEvent, item: HistoryItem) {
  const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
  selected.value = item
  await nextTick()
  const el = menu.value
  if (!el) return
  el.showPopover()
  el.style.left = `${Math.min(e.clientX || rect.left, innerWidth - el.offsetWidth - 6)}px`
  el.style.top = `${Math.min(e.clientY || rect.bottom, innerHeight - el.offsetHeight - 6)}px`
  el.querySelector<HTMLButtonElement>('button:enabled')?.focus()
}
async function copyField(key: keyof typeof fields) {
  const value = selected.value?.[key]
  menu.value?.hidePopover()
  if (!value) return
  const ok = await copyText(value)
  toast(ok ? `${fields[key]}已复制` : '复制失败，请手动复制', ok ? 'success' : 'error')
}
function preview(e: MouseEvent, item: HistoryItem) {
  if (item.has_image && !(e.target as Element).closest('button')) emit('view', item)
}
</script>

<template>
  <div class="card rec-card" role="table" aria-label="我的录用记录">
    <div class="rec-head" role="row">
      <span role="columnheader" title="按工作日期分组，重试更新后显示最近入库时间">入库时间</span>
      <span class="rec-c-title" role="columnheader">标题</span>
      <span class="rec-author" role="columnheader">作者</span>
      <span class="rec-journal" role="columnheader">所属期刊</span>
      <span class="rec-tpl" role="columnheader">期刊时间</span>
      <span class="rec-pt" role="columnheader">合作代理</span>
          <span role="columnheader">入库状态</span>
      <span class="rec-ms" role="columnheader">耗时</span>
      <span role="columnheader">操作</span>
    </div>
    <template v-for="g in groups" :key="g.key">
      <!-- 分组标题兼"只看这天"按钮：比让员工在两个日期框里手打快得多。
           语义上是跨整行的分组行（row > cell[aria-colspan=9]），视觉仍是一条全宽按钮。
           列数必须与 .rec-head 的 9 个 columnheader 一致，否则读屏会错位报列。 -->
      <div role="row">
        <div role="cell" aria-colspan="9" class="rec-group-cell">
          <button
            class="date-group"
            :class="{ picked: isPickedDay(g.key) }"
            :aria-pressed="isPickedDay(g.key)"
            :title="isPickedDay(g.key) ? '取消只看这天' : `只看 ${g.key} 这天`"
            @click="emit('toggle-day', g.key)"
          >
            <span>{{ g.label }}</span>
            <span class="dg-count">{{ hasMore ? '已加载 ' : '' }}{{ g.list.length }} 条</span>
          </button>
        </div>
      </div>
      <div v-for="it in g.list" :key="it.id" class="rec-row" :class="{ failed: it.status !== 'success' }">
        <div class="rec-main" role="row" @dblclick="preview($event, it)" @contextmenu.prevent="showMenu($event, it)">
          <span class="rec-time" role="cell" :title="`${fmtShort(it.created_at).date} ${fmtShort(it.created_at).time}`">
            <span v-if="fmtShort(it.created_at).date !== g.key" class="rt-date">{{ fmtShort(it.created_at).date }}</span>
            <span v-if="fmtShort(it.created_at).time" class="rt-clock">{{ fmtShort(it.created_at).time }}</span>
          </span>
          <span class="rec-c-title" role="cell">
            <button
              type="button"
              class="rec-thumb"
              :disabled="!it.has_image"
              :tabindex="it.has_image ? 0 : -1"
              :aria-label="it.has_image ? `查看「${it.title || '我的录用记录'}」大图` : '这条记录没有成品图'"
              @click="it.has_image && emit('view', it)"
            >
              <HistoryThumbnail v-if="it.has_image" :item="it" />
              <span v-else class="noimg">无图</span>
            </button>
            <span class="rec-title-wrap">
              <span class="rec-title-text" :title="it.title">{{ it.title || '(无标题)' }}</span>
              <button
                v-if="it.status !== 'success' && it.error_message"
                type="button"
                class="rec-err"
                :title="errText(it).detail"
                aria-haspopup="dialog"
                @click.stop="emit('detail', it)"
              >{{ errText(it).summary }}</button>
            </span>
          </span>
          <span class="rec-author" role="cell" :title="it.author">{{ it.author || '—' }}</span>
          <span class="rec-journal" role="cell" :title="it.journal_name">{{ it.journal_name || '—' }}</span>
          <span class="rec-tpl" role="cell" :title="it.template_name">{{ it.template_name }}</span>
          <span class="rec-pt" role="cell" :title="it.partner_name">{{ it.partner_name || '—' }}</span>
          <span class="rec-status" role="cell" :class="it.status === 'success' ? 'ok' : 'bad'">
            {{ it.status === 'success' ? '已入库' : '非成功成果' }}
          </span>
          <span class="rec-ms" role="cell">{{ ms(it.processing_ms) }}</span>
          <span class="rec-act" role="cell">
            <button v-if="it.status === 'success' && it.has_image" class="link" @click="emit('view', it)">预览</button>
            <button v-else class="link" @click="emit('detail', it)">{{ it.status === 'success' ? '详情' : '原因' }}</button>
            <button class="link" title="用这条记录填写主窗口" @click="sendRefill(it)">回填</button>
            <button class="icon-btn" title="更多操作" aria-label="更多操作" @click="showMenu($event, it)"><Ellipsis :size="16" /></button>
          </span>
        </div>
      </div>
    </template>
  </div>
  <div ref="menu" popover="auto" class="record-menu history-menu">
    <button v-if="selected" @click="showDetail">查看详情</button>
    <button v-for="(label, key) in fields" :key="key" :disabled="!selected?.[key]" @click="copyField(key)">复制{{ label }}</button>
    <button v-if="selected" @click="menu?.hidePopover(); sendRefill(selected)">用这条记录填写主窗口</button>
  </div>
</template>
