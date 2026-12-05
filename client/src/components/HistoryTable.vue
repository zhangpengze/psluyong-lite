<script setup lang="ts">
import { ref, watch } from 'vue'
import { api, type HistoryItem } from '../api/sidecar'
import { formatTimeParts } from '../utils/history'
import { useToast } from '../composables/useToast'
import { copyText } from '../utils/clipboard'

/**
 * 按日期分组的记录列表：整张表只有一个表头（sticky 吸顶），
 * 日期组标题变成表内的一行分隔。原来每进一个日期组就重画一次表头，
 * 三组就白花 68px 高度，一屏少看两行。
 */
const props = defineProps<{
  groups: { key: string; label: string; list: HistoryItem[] }[]
  dStart: string
  dEnd: string
}>()
const emit = defineEmits<{ 'toggle-day': [key: string]; view: [item: HistoryItem] }>()

const { toast } = useToast()
/** 展开的失败记录 id：默认只显示一行摘要，点开看完整错误；换区间后自动收起 */
const expandedErrors = ref<Set<number>>(new Set())
watch(
  () => props.groups,
  () => expandedErrors.value.clear(),
)

function toggleError(id: number) {
  const next = new Set(expandedErrors.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedErrors.value = next
}

/** 是否正只看这一天 */
function isPickedDay(key: string): boolean {
  return props.dStart === key && props.dEnd === key
}

/** 列表行里的时间：日期、时刻分两行，完整年份不丢，还能给标题让出约 28px */
function fmtShort(iso: string): { date: string; time: string } {
  return formatTimeParts(iso)
}

function ms(processingMs?: number): string {
  return processingMs ? `${(processingMs / 1000).toFixed(1)}s` : '—'
}

async function copyName(it: HistoryItem) {
  const name = it.image_filename || ''
  if (!name) {
    toast('这条记录没有成品图', 'warning')
    return
  }
  const ok = await copyText(name)
  toast(ok ? '文件名已复制' : '复制失败，请手动复制', ok ? 'success' : 'error')
}
</script>

<template>
  <div class="card rec-card" role="table" aria-label="录用记录">
    <div class="rec-head" role="row">
      <span role="columnheader">时间</span>
      <span class="rec-c-title" role="columnheader">标题</span>
      <span class="rec-author" role="columnheader">作者</span>
      <span class="rec-tpl" role="columnheader">模板</span>
      <span class="rec-pt" role="columnheader">合作伙伴</span>
      <span role="columnheader">状态</span>
      <span role="columnheader">耗时</span>
      <span role="columnheader">操作</span>
    </div>
    <template v-for="g in groups" :key="g.key">
      <!-- 分组标题兼"只看这天"按钮：比让员工在两个日期框里手打快得多。
           语义上是跨整行的分组行（row > cell[aria-colspan=8]），视觉仍是一条全宽按钮。 -->
      <div role="row">
        <div role="cell" aria-colspan="8">
          <button
            class="date-group"
            :class="{ picked: isPickedDay(g.key) }"
            :title="isPickedDay(g.key) ? '取消只看这天' : `只看 ${g.key} 这天`"
            @click="emit('toggle-day', g.key)"
          >
            <span>{{ g.label }}</span>
            <span class="dg-count">{{ g.list.length }} 条</span>
          </button>
        </div>
      </div>
      <div v-for="it in g.list" :key="it.id" class="rec-row" :class="{ failed: it.status !== 'success' }">
        <div class="rec-main" role="row">
          <span class="rec-time" role="cell" :title="`${fmtShort(it.created_at).date} ${fmtShort(it.created_at).time}`">
            <span class="rt-date">{{ fmtShort(it.created_at).date }}</span>
            <span v-if="fmtShort(it.created_at).time" class="rt-clock">{{ fmtShort(it.created_at).time }}</span>
          </span>
          <span class="rec-c-title" role="cell">
            <span
              class="rec-thumb"
              role="button"
              :tabindex="it.has_image ? 0 : -1"
              :aria-label="it.has_image ? '查看大图' : undefined"
              @click="it.has_image && emit('view', it)"
              @keydown.enter.prevent="it.has_image && emit('view', it)"
            >
              <img v-if="it.has_image" :src="api.imageUrl(it.id, false, it.created_at)" alt="" loading="lazy" decoding="async" />
              <span v-else class="noimg">无图</span>
            </span>
            <span class="rec-title-wrap">
              <span class="rec-title-text" :title="it.title">{{ it.title || '(无标题)' }}</span>
              <button
                v-if="it.status !== 'success' && it.error_message"
                type="button"
                class="rec-err"
                :class="{ expanded: expandedErrors.has(it.id) }"
                :title="expandedErrors.has(it.id) ? '收起完整错误' : '展开完整错误'"
                :aria-expanded="expandedErrors.has(it.id)"
                @click.stop="toggleError(it.id)"
              >{{ it.error_message }}</button>
            </span>
          </span>
          <span class="rec-author" role="cell" :title="it.author">{{ it.author || '—' }}</span>
          <span class="rec-tpl" role="cell" :title="it.template_name">{{ it.template_name }}</span>
          <span class="rec-pt" role="cell" :title="it.partner_name">{{ it.partner_name || '—' }}</span>
          <span class="rec-status" role="cell" :class="it.status === 'success' ? 'ok' : 'bad'">
            {{ it.status === 'success' ? '成功' : '失败' }}
          </span>
          <span class="rec-ms" role="cell">{{ ms(it.processing_ms) }}</span>
          <span class="rec-act" role="cell">
            <a class="link" role="button" tabindex="0" @click="copyName(it)" @keydown.enter.prevent="copyName(it)">复制名</a>
          </span>
        </div>
      </div>
    </template>
  </div>
</template>
