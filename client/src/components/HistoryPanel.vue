<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { api, type ClientConfig, type HistoryItem, type TemplateItem } from '../api/sidecar'
import { useHistoryQuery } from '../composables/useHistoryQuery'
import { useConfirm } from '../composables/useConfirm'
import { useToast } from '../composables/useToast'
import HistoryStates from './HistoryStates.vue'
import HistoryTable from './HistoryTable.vue'
import HistoryThumbnail from './HistoryThumbnail.vue'
import HistoryLightbox from './HistoryLightbox.vue'
import AppIcon from './AppIcon.vue'
import { CheckCircle2, Download, FolderOpen, Image as ImageIcon, RefreshCw, X } from 'lucide-vue-next'
import { copyText } from '../utils/clipboard'
import { sendRefill } from '../composables/useRefill'
import { formatTime } from '../utils/history'

const props = defineProps<{
  version: number
  config: ClientConfig | null
  templates: TemplateItem[]
  partners: string[]
  serverOk?: boolean
}>()
const emit = defineEmits<{
  'open-settings': []
}>()

// 查询状态（区间/日期/筛选/加载/分组）全在 useHistoryQuery 里
const {
  RANGES,
  range,
  custom,
  dStart,
  dEnd,
  todayStr,
  todayCount,
  includesToday,
  cachedAt,
  unconfigured,
  localItems,
  localTotal,
  spanStart,
  spanEnd,
  keyword,
  refreshing,
  loading,
  error,
  items,
  displayItems,
  fTemplate,
  fJournal,
  fPartner,
  fStatus,
  templateOptions,
  journalOptions,
  partnerOptions,
  groups,
  total,
  page,
  pages,
  loadingMore,
  hasUpdates,
  loadMore,
  exporting,
  exportLimit,
  exportMsg,
  exportDir,
  exportRecords,
  pickQuick,
  clearDates,
  toggleDay,
  reload,
} = useHistoryQuery({
  scope: props.config?.employee_name && props.config.server_url
    ? JSON.stringify([props.config.server_url, props.config.employee_name]) : undefined,
  offline: () => props.serverOk === false,
  version: () => props.version,
})

/** 大图预览中的记录 */
const viewing = ref<HistoryItem | null>(null)
const detailItem = ref<HistoryItem | null>(null)
const viewMode = ref<'table' | 'gallery'>('table')
const searchInput = ref<HTMLInputElement | null>(null)
const content = ref<HTMLElement | null>(null)

const summaryCards = computed(() => {
  const partial = items.value.length < total.value
  return [
    { label: hasFilters.value ? '筛选结果' : '当前范围', value: total.value, icon: '' },
    { label: hasFilters.value ? '今日匹配' : '今日记录', value: includesToday.value ? todayCount.value : undefined, icon: '' },
    { label: partial ? '已加载 · 未加载完' : '已加载', value: items.value.length, icon: 'success' },
    { label: '含成品图', value: items.value.filter(it => it.has_image).length, icon: '' },
  ]
})
const previewItems = computed(() => displayItems.value.filter(it => it.has_image))
const drawerClose = ref<HTMLButtonElement>()
const drawerPanel = ref<HTMLElement | null>(null)
let previousFocus: HTMLElement | null = null
watch(detailItem, async (item, old) => {
  if (item && !old) {
    previousFocus = document.activeElement as HTMLElement | null
    await nextTick()
    drawerClose.value?.focus()
  } else if (!item) {
    await nextTick()
    if (!viewing.value) previousFocus?.focus()
  }
})
watch(items, rows => {
  if (viewing.value) viewing.value = rows.find(it => it.id === viewing.value?.id && it.has_image) ?? null
  if (detailItem.value) detailItem.value = rows.find(it => it.id === detailItem.value?.id) ?? null
})
const onlineLabel = computed(() => unconfigured.value ? '本机模式' : props.serverOk == null ? '状态未知' : props.serverOk ? '在线' : '离线')
const onlineClass = computed(() => props.serverOk == null ? 'unknown' : props.serverOk ? 'online' : 'offline')

watch([() => props.config?.employee_name, () => props.config?.server_url, () => props.config?.api_key], () => {
  viewing.value = null
  detailItem.value = null
})

watch([viewMode, keyword, fJournal, fTemplate, fPartner, fStatus, range, dStart, dEnd], () => {
  if (content.value) content.value.scrollTop = 0
})

/** 任一筛选（含关键词）生效：有结果时也能一键还原，不用逐个改回"全部" */
const hasFilters = computed(
  () => !!(keyword.value || fJournal.value || fTemplate.value || fPartner.value || fStatus.value),
)
/** 只清筛选，不动日期区间——区间是"看哪段时间"，不是筛选 */
function clearFilters() {
  keyword.value = ''
  fJournal.value = ''
  fTemplate.value = ''
  fPartner.value = ''
  fStatus.value = ''
}

async function copyDetailField(label: string, value?: string) {
  if (!value) return
  const ok = await copyText(value)
  toast(ok ? `${label}已复制` : '复制失败，请手动复制', ok ? 'success' : 'error')
}

function closeDetail() {
  detailItem.value = null
}

/** 抽屉切到灯箱时先把焦点还回列表，灯箱卸载后才能准确还原到原入口。 */
async function viewDetailImage() {
  const item = detailItem.value
  if (!item) return
  detailItem.value = null
  await nextTick()
  previousFocus?.focus()
  viewing.value = item
}

function onDrawerKeydown(e: KeyboardEvent) {
  if (e.key !== 'Tab') return
  const box = drawerPanel.value
  if (!box) return
  const nodes = Array.from(box.querySelectorAll<HTMLElement>(
    'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])',
  ))
  if (!nodes.length) return
  const first = nodes[0]
  const last = nodes[nodes.length - 1]
  if (!box.contains(document.activeElement)) {
    e.preventDefault()
    ;(e.shiftKey ? last : first).focus()
  } else if (e.shiftKey && document.activeElement === first) {
    e.preventDefault()
    last.focus()
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault()
    first.focus()
  }
}
const { confirmState } = useConfirm()
const { toast } = useToast()
const openingFolder = ref<'' | 'output' | 'exports'>('')

async function openOutDir() {
  if (openingFolder.value) return
  const dir = props.config?.output_dir
  // 目录没配置 / 打开失败都要说话：静默 return 在员工看来就是"点了没反应"
  if (!dir) {
    toast('还没有成品保存目录，请到设置里指定', 'warning')
    return
  }
  openingFolder.value = 'output'
  try {
    const r = await api.openFolder(dir)
    if (!r.ok) toast(r.error || '打开文件夹失败，请手动打开', 'error')
  } catch {
    toast('打开文件夹失败，请手动打开', 'error')
  } finally {
    openingFolder.value = ''
  }
}

async function openExportsDir() {
  if (!exportDir.value || openingFolder.value) return
  openingFolder.value = 'exports'
  try {
    const r = await api.openFolder(exportDir.value)
    if (!r.ok) toast(r.error || '打开文件夹失败，请手动打开', 'error')
  } catch {
    toast('打开文件夹失败，请手动打开', 'error')
  } finally {
    openingFolder.value = ''
  }
}

function onLightboxKeydown(e: KeyboardEvent) {
  if (e.defaultPrevented || e.key !== 'Escape' || (!viewing.value && !detailItem.value)) return
  // 确认框开着时 Esc 只关最上层（由确认框自己处理），别把灯箱一起带走
  if (confirmState.value) return
  if (viewing.value) viewing.value = null
  else detailItem.value = null
}

onMounted(() => window.addEventListener('keydown', onLightboxKeydown))
onUnmounted(() => window.removeEventListener('keydown', onLightboxKeydown))
</script>

<template>
  <div class="rec">
    <header class="rec-header" :inert="!!detailItem || !!viewing">
      <div class="rec-heading">
        <div class="rec-name">
          <h2>我的录用记录</h2>
          <div class="rec-identity">
            <span :title="config?.employee_name">{{ config?.employee_name || '未设置员工' }}</span>
            <span class="rec-online" :class="onlineClass"><i />{{ onlineLabel }}</span>
          </div>
        </div>
        <div class="rec-header-actions">
          <button class="btn sm" :disabled="refreshing || loading || loadingMore" @click="reload">
            <RefreshCw :size="14" :class="{ spinning: refreshing }" />刷新记录
          </button>
          <button class="btn ghost sm" :disabled="exporting || loading || !!error || !!cachedAt || !config?.employee_name"
            title="按日期导出，不受搜索词和下拉筛选影响" @click="exportRecords(false)">
            <Download :size="14" />{{ exporting ? '导出中…' : '按日期导出 CSV' }}
          </button>
        </div>
      </div>
      <div class="rec-summary" aria-label="录用记录摘要">
        <div v-for="card in summaryCards" :key="card.label" class="summary-card" :class="card.icon || ''">
          <CheckCircle2 v-if="card.icon === 'success'" :size="15" />
          <span>{{ card.label }}</span>
          <strong>{{ loading || error ? '—' : card.value ?? '—' }}</strong>
        </div>
      </div>
    </header>

    <div class="rec-tools" :inert="!!detailItem || !!viewing">
      <div class="range-row">
        <div class="segments">
          <button
            v-for="r in RANGES"
            :key="r.key"
            class="range-chip"
            :class="{ active: !custom && range === r.key }"
            :aria-pressed="!custom && range === r.key"
            @click="pickQuick(r.key)"
          >
            {{ r.label }}
          </button>
        </div>
        <span class="date-pick" :class="{ active: custom }">
          <input
            v-model="dStart"
            class="dchip"
            type="date"
            :max="todayStr"
            title="起始日期（含当天）"
            aria-label="起始日期"
          />
          <span class="dash">~</span>
          <input
            v-model="dEnd"
            class="dchip"
            type="date"
            :max="todayStr"
            title="结束日期（含当天）"
            aria-label="结束日期"
          />
          <button v-if="custom" class="dclear" title="清掉日期，回到快捷区间" aria-label="清掉日期" @click="clearDates">
            <AppIcon name="close" :size="12" />
          </button>
        </span>
      </div>
      <div class="view-toggle" role="group" aria-label="记录视图">
        <button :class="{ active: viewMode === 'table' }" :aria-pressed="viewMode === 'table'" @click="viewMode = 'table'" aria-label="表格视图">表格<span>视图</span></button>
        <button :class="{ active: viewMode === 'gallery' }" :aria-pressed="viewMode === 'gallery'" @click="viewMode = 'gallery'" aria-label="图片视图">图片<span>视图</span></button>
      </div>
    </div>

    <!-- 筛选行：期刊 / 合作代理 / 状态 -->
    <div class="rec-filters" :inert="!!detailItem || !!viewing">
      <div class="search">
        <span class="s-ico"><AppIcon name="search" :size="14" /></span>
        <input ref="searchInput" v-model="keyword" type="text" aria-label="搜索记录"
          @keydown.esc="!$event.isComposing && (keyword = '')"
          placeholder="搜索作者 / 标题 / 所属期刊 / 期刊时间 / 合作代理"
          title="搜索本人已入库的成功录用记录" spellcheck="false" />
        <button v-if="keyword" class="s-clear" title="清空搜索" aria-label="清空搜索" @click="keyword = ''; searchInput?.focus()">
          <AppIcon name="close" :size="12" />
        </button>
      </div>
      <select v-model="fJournal" class="fchip" :class="{ active: fJournal }" aria-label="筛选所属期刊">
        <option value="">全部所属期刊</option>
        <option v-for="j in journalOptions" :key="j" :value="j">{{ j }}</option>
      </select>
      <select v-model="fTemplate" class="fchip" :class="{ active: fTemplate }" aria-label="筛选期刊时间">
        <option value="">全部期刊时间</option>
        <option v-for="t in templateOptions" :key="t" :value="t">{{ t }}</option>
      </select>
      <select v-model="fPartner" class="fchip" :class="{ active: fPartner }" aria-label="筛选合作代理">
        <option value="">全部合作代理</option>
        <option v-for="p in partnerOptions" :key="p" :value="p">{{ p }}</option>
      </select>
      <button v-if="hasFilters" class="link rf-clear" title="清空所属期刊/期刊时间/合作代理筛选与搜索词" @click="clearFilters">
        清除筛选
      </button>
    </div>

    <!-- 加载 / 错误 / 空态（内部优先级同原先的 v-if 链），否则是记录表 -->
    <div v-if="unconfigured" class="hint" role="status">
      未连接服务器：这里显示保存在本机的记录。到「设置 → 连接」填好服务器地址和密钥后，会自动上传并显示全部历史。
      <button class="link" @click="emit('open-settings')">去连接</button>
    </div>
    <div v-else-if="cachedAt" class="hint" role="status">本地缓存 · {{ formatTime(cachedAt) }} 保存，联网后请刷新。仅显示缓存的记录，图片可能无法加载。</div>
    <div v-else-if="exportLimit && !loading && !error && (hasFilters || total > exportLimit)" class="hint" role="status">
      {{ hasFilters ? "按日期导出会忽略筛选。" : "" }}单次最多导出最近 {{ exportLimit.toLocaleString('zh-CN') }} 条，超出请按日期分批导出。
    </div>
    <div v-else-if="error && localItems.length" class="hint" role="status">
      暂时连不上服务器。以下是保存在本机、等待上传的记录；服务器恢复后自动同步。
    </div>
    <div ref="content" class="rec-content" :inert="!!detailItem || !!viewing">
      <section v-if="!loading && (unconfigured || error) && localItems.length" class="local-queue" aria-label="本机待上传记录">
        <div v-for="(row, index) in localItems" :key="index" class="local-row" :class="{ dead: row.dead }">
          <span class="lq-state">{{ row.dead ? '需处理' : '待上传' }}</span>
          <div class="lq-main">
            <b :title="row.title">{{ row.title || '(无标题)' }}</b>
            <span>{{ [row.date, row.author, row.template, row.partner].filter(Boolean).join(' · ') }}</span>
            <span v-if="row.reason" class="lq-reason" :title="row.reason">{{ row.reason }}</span>
          </div>
          <span class="lq-image">{{ row.buffered ? '含成品图' : '无图' }}</span>
        </div>
        <p v-if="localTotal > localItems.length" class="hint">仅显示最近 {{ localItems.length }} 条，共 {{ localTotal }} 条。连接服务器后可查看全部。</p>
      </section>
      <HistoryStates
        v-else-if="loading || (!!error && !localItems.length) || (!unconfigured && (items.length === 0 || displayItems.length === 0)) || (unconfigured && !localItems.length)"
        :loading="loading"
        :error="unconfigured ? '' : error"
        :empty-total="items.length === 0 && (!hasFilters || !config?.employee_name)"
        :empty-filtered="displayItems.length === 0"
        :has-more="page < pages"
        :custom="custom"
        :range="range"
        :employee-name="config ? config.employee_name : null"
        :local-only="unconfigured"
        @reload="reload"
        @clear-filters="clearFilters"
        @need-settings="emit('open-settings')"
      />
      <HistoryTable
        v-else-if="viewMode === 'table'"
        :groups="groups"
        :has-more="items.length < total"
        :d-start="dStart"
        :d-end="dEnd"
        @toggle-day="toggleDay"
        @view="viewing = $event"
        @detail="detailItem = $event"
      />
      <div v-else aria-label="录用图片画廊">
        <section v-for="g in groups" :key="g.key" class="gallery-group">
          <button class="date-group" :class="{ picked: dStart === g.key && dEnd === g.key }"
            :aria-pressed="dStart === g.key && dEnd === g.key" @click="toggleDay(g.key)">
            {{ g.label }}<span class="dg-count">{{ items.length < total ? '已加载 ' : '' }}{{ g.list.length }} 条</span>
          </button>
          <div class="gallery-grid">
            <article v-for="it in g.list" :key="it.id" class="gallery-card" :class="{ failed: it.status !== 'success' }">
              <button class="gallery-image" :disabled="!it.has_image" :aria-label="it.has_image ? `查看「${it.title || '我的录用记录'}」大图` : '这条记录没有成品图'" @click="it.has_image && (viewing = it)">
                <HistoryThumbnail v-if="it.has_image" :item="it" />
                <span v-else><ImageIcon :size="20" />无图</span>
              </button>
              <div class="gallery-body">
                <div class="gallery-title" :title="it.title">{{ it.title || '(无标题)' }}</div>
                <div class="gallery-meta">{{ it.author || '—' }} · {{ it.template_name }}</div>
                <div class="gallery-foot">
                  <span class="rec-status" :class="it.status === 'success' ? 'ok' : 'bad'">{{ it.status === 'success' ? '已入库' : '非成功成果' }}</span>
                  <button class="link" @click="detailItem = it">详情</button>
                  <button class="link" @click="sendRefill(it)">回填</button>
                </div>
              </div>
            </article>
          </div>
        </section>
      </div>
    </div>

    <!-- 底部操作：翻页 / 导出自己的记录 / 打开本机输出目录 -->
    <div class="rec-foot" :inert="!!detailItem || !!viewing">
      <span v-if="!loading && !error" class="rf-count" role="status">
        <template v-if="custom && spanStart && spanEnd">{{ spanStart === spanEnd ? spanStart : spanStart + ' ~ ' + spanEnd }} · </template>
        已加载 {{ items.length }} 条
      </span>
      <button v-if="hasFilters && items.length && !error && !cachedAt" class="link" :disabled="exporting || loading"
        @click="exportRecords(true)">导出筛选结果 CSV</button>
      <button v-if="hasUpdates" class="link" :disabled="refreshing || loadingMore" @click="reload">有新记录，刷新</button>
      <button
        v-if="page < pages"
        class="link"
        :disabled="loadingMore || refreshing"
        @click="loadMore"
      >
        {{ loadingMore ? '加载中…' : `加载更多（${page}/${pages}）` }}
      </button>
      <!-- 提示行只放文件名，完整目录挂在 title 上；导出的目录不在"输出文件夹"里，
           所以单独给一个入口，不然员工只知道"导出了"，找不到文件 -->
      <span v-if="exportMsg" class="export-msg" :title="exportDir || exportMsg">{{ exportMsg }}</span>
      <button v-if="exportDir" class="link" :disabled="!!openingFolder" :title="exportDir" @click="openExportsDir">打开 CSV 文件夹</button>
      <span class="spacer" />
      <button type="button" class="link folder-link" :disabled="!!openingFolder" @click="openOutDir"><FolderOpen :size="14" />打开成品文件夹</button>
    </div>

    <HistoryLightbox v-if="viewing" :item="viewing" :items="previewItems" :opening-output="openingFolder === 'output'"
      @view="viewing = $event" @close="viewing = null" @open-output="openOutDir" />

    <aside v-if="detailItem" class="record-drawer" aria-label="记录详情" @click.self="closeDetail">
      <div ref="drawerPanel" class="drawer-panel" role="dialog" aria-modal="true" aria-label="录用记录详情"
        @keydown="onDrawerKeydown">
        <div class="drawer-head">
          <div>
            <span class="drawer-kicker">录用记录详情</span>
            <h3>{{ detailItem.title || '(无标题)' }}</h3>
            <button v-if="detailItem.title" class="link" @click="copyDetailField('标题', detailItem.title)">复制标题</button>
          </div>
          <button ref="drawerClose" class="icon-btn" title="关闭详情" aria-label="关闭详情" @click="closeDetail"><X :size="16" /></button>
        </div>
        <div class="drawer-status" :class="detailItem.status === 'success' ? 'ok' : 'bad'">
          {{ detailItem.status === 'success' ? '已入库成功投稿' : '非成功成果' }}
        </div>
        <dl class="drawer-fields">
          <div><dt>作者</dt><dd>{{ detailItem.author || '—' }} <button class="link" v-if="detailItem.author" @click="copyDetailField('作者', detailItem.author)">复制</button></dd></div>
          <div><dt>所属期刊</dt><dd>{{ detailItem.journal_name || '未填所属期刊' }}</dd></div>
          <div><dt>期刊时间</dt><dd>{{ detailItem.template_name }}</dd></div>
          <div><dt>合作代理</dt><dd>{{ detailItem.partner_name || '未指定' }}</dd></div>
          <div><dt>工作日期</dt><dd>{{ detailItem.work_date }}</dd></div>
          <div><dt>耗时</dt><dd>{{ detailItem.processing_ms ? (detailItem.processing_ms / 1000).toFixed(1) + ' 秒' : '—' }}</dd></div>
          <div><dt>入库时间</dt><dd>{{ formatTime(detailItem.created_at) }}</dd></div>
          <div v-if="detailItem.image_filename"><dt>成品文件</dt><dd>{{ detailItem.image_filename }} <button class="link" @click="copyDetailField('文件名', detailItem.image_filename)">复制</button></dd></div>
        </dl>
        <div class="drawer-actions">
          <button v-if="detailItem.has_image" class="btn sm" @click="viewDetailImage"><ImageIcon :size="14" />查看图片</button>
          <button class="btn ghost sm" @click="sendRefill(detailItem); closeDetail()">用这条记录填写主窗口</button>
          <button class="btn ghost sm" :disabled="!!openingFolder" @click="openOutDir"><FolderOpen :size="14" />打开成品目录</button>
        </div>
      </div>
    </aside>
  </div>
</template>
