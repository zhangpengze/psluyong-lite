<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, type ClientConfig, type HistoryItem, type TemplateItem } from '../api/sidecar'
import { useHistoryQuery } from '../composables/useHistoryQuery'
import { useConfirm } from '../composables/useConfirm'
import { useToast } from '../composables/useToast'
import HistoryStates from './HistoryStates.vue'
import HistoryTable from './HistoryTable.vue'
import HistoryLightbox from './HistoryLightbox.vue'

const props = defineProps<{
  version: number
  config: ClientConfig | null
  templates: TemplateItem[]
  partners: string[]
}>()
const emit = defineEmits<{
  stats: [{ total: number; today: number }]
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
  keyword,
  refreshing,
  loading,
  error,
  items,
  displayItems,
  fTemplate,
  fPartner,
  fStatus,
  templateOptions,
  partnerOptions,
  summary,
  groups,
  page,
  pages,
  loadingMore,
  loadMore,
  exporting,
  exportMsg,
  exportDir,
  exportRecords,
  pickQuick,
  clearDates,
  toggleDay,
  clearAllFilters,
  reload,
} = useHistoryQuery({
  version: () => props.version,
  onStats: (s) => emit('stats', s),
})

/** 大图预览中的记录 */
const viewing = ref<HistoryItem | null>(null)

/** 任一筛选（含关键词）生效：有结果时也能一键还原，不用逐个改回"全部" */
const hasFilters = computed(
  () => !!(keyword.value || fTemplate.value || fPartner.value || fStatus.value),
)
/** 只清筛选，不动日期区间——区间是"看哪段时间"，不是筛选 */
function clearFilters() {
  keyword.value = ''
  fTemplate.value = ''
  fPartner.value = ''
  fStatus.value = ''
}
const { confirmState } = useConfirm()
const { toast } = useToast()

function openOutDir() {
  const dir = props.config?.output_dir
  // 目录没配置 / 打开失败都要说话：静默 return 在员工看来就是"点了没反应"
  if (!dir) {
    toast('还没有输出目录，请到设置里指定', 'warning')
    return
  }
  void api
    .openFolder(dir)
    .then((r) => {
      if (!r.ok) toast('打开文件夹失败，请手动打开', 'error')
    })
    .catch(() => toast('打开文件夹失败，请手动打开', 'error'))
}

function openExportsDir() {
  if (!exportDir.value) return
  void api
    .openFolder(exportDir.value)
    .then((r) => {
      if (!r.ok) toast('打开文件夹失败，请手动打开', 'error')
    })
    .catch(() => toast('打开文件夹失败，请手动打开', 'error'))
}

function onLightboxKeydown(e: KeyboardEvent) {
  if (e.key !== 'Escape' || !viewing.value) return
  // 确认框开着时 Esc 只关最上层（由确认框自己处理），别把灯箱一起带走
  if (confirmState.value) return
  viewing.value = null
}

onMounted(() => window.addEventListener('keydown', onLightboxKeydown))
onUnmounted(() => window.removeEventListener('keydown', onLightboxKeydown))
</script>

<template>
  <div class="rec">
    <!-- 工具行：区间 + 自定义日期 + 条数 + 搜索 + 刷新挤在一行。
         原来这里还有一条独立的「统计带」（全部记录 / 今日生成两块大胶囊），
         它说的和筛选行右边的「显示 N 条」是同一件事，白占 40px 高度，已合并成
         区间后面那行小字。
         日期框常驻而不是收进弹层：员工抱怨的正是"想按日期看却没有入口"，
         藏起来等于没做。 -->
    <div class="rec-tools">
      <div class="range-row">
        <button
          v-for="r in RANGES"
          :key="r.key"
          class="range-chip"
          :class="{ active: !custom && range === r.key }"
          @click="pickQuick(r.key)"
        >
          {{ r.label }}
        </button>
        <span class="dlabel">日期</span>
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
            <svg viewBox="0 0 16 16" width="9" height="9">
              <line x1="3.5" y1="3.5" x2="12.5" y2="12.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
              <line x1="12.5" y1="3.5" x2="3.5" y2="12.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
            </svg>
          </button>
        </span>
      </div>
      <div class="search">
        <span class="s-ico">
          <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round">
            <circle cx="7" cy="7" r="4.2" />
            <line x1="10.2" y1="10.2" x2="13.6" y2="13.6" />
          </svg>
        </span>
        <input
          v-model="keyword"
          type="text"
          aria-label="搜索记录"
          placeholder="搜索作者 / 标题 / 模板 / 合作伙伴"
          title="作者、标题、模板、合作伙伴都能搜"
          spellcheck="false"
        />
        <button v-if="keyword" class="s-clear" title="清空搜索" aria-label="清空搜索" @click="keyword = ''">
          <svg viewBox="0 0 16 16" width="10" height="10">
            <line x1="3.5" y1="3.5" x2="12.5" y2="12.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
            <line x1="12.5" y1="3.5" x2="3.5" y2="12.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
          </svg>
        </button>
        <button
          class="s-clear refresh-btn"
          :class="{ spinning: refreshing }"
          :disabled="refreshing"
          title="刷新（重新从服务器拉取）"
          aria-label="刷新记录"
          @click="reload"
        >
          <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">
            <path d="M13.2 8a5.2 5.2 0 1 1-1.6-3.7" />
            <path d="M13.4 2.6v3.2h-3.2" />
          </svg>
        </button>
      </div>
    </div>

    <!-- 筛选行：模板 / 合作伙伴 / 状态 -->
    <div class="rec-filters">
      <span class="rf-label">筛选</span>
      <select v-model="fTemplate" class="fchip" aria-label="筛选模板">
        <option value="">全部模板</option>
        <option v-for="t in templateOptions" :key="t" :value="t">{{ t }}</option>
      </select>
      <select v-model="fPartner" class="fchip" aria-label="筛选合作伙伴">
        <option value="">全部合作伙伴</option>
        <option v-for="p in partnerOptions" :key="p" :value="p">{{ p }}</option>
      </select>
      <select v-model="fStatus" class="fchip" aria-label="筛选状态">
        <option value="">全部状态</option>
        <option value="success">成功</option>
        <option value="failed">失败</option>
      </select>
      <button v-if="hasFilters" class="link rf-clear" title="清空模板/合作伙伴/状态筛选与搜索词" @click="clearFilters">
        清除筛选
      </button>
      <!-- 计数靠 margin-left:auto 右贴：窗口拉窄筛选行折行后，
           它会落在自己那行的右侧，不再掉到行首孤零零挂着 -->
      <span class="rf-count">{{ summary }}</span>
    </div>

    <!-- 加载 / 错误 / 空态（内部优先级同原先的 v-if 链），否则是记录表 -->
    <HistoryStates
      v-if="loading || !!error || items.length === 0 || displayItems.length === 0"
      :loading="loading"
      :error="error"
      :empty-total="items.length === 0"
      :empty-filtered="displayItems.length === 0"
      :custom="custom"
      :range="range"
      :employee-name="config ? config.employee_name : null"
      @reload="reload"
      @clear-filters="clearAllFilters"
      @need-settings="emit('open-settings')"
    />
    <HistoryTable
      v-else
      :groups="groups"
      :d-start="dStart"
      :d-end="dEnd"
      @toggle-day="toggleDay"
      @view="viewing = $event"
    />

    <!-- 底部操作：翻页 / 导出自己的记录 / 打开本机输出目录 -->
    <div v-if="!loading && !error && items.length" class="rec-foot">
      <button
        v-if="page < pages"
        class="link"
        :disabled="loadingMore"
        @click="loadMore"
      >
        {{ loadingMore ? '加载中…' : `加载更多（${page}/${pages}）` }}
      </button>
      <button class="link" :disabled="exporting" @click="exportRecords">
        {{ exporting ? '导出中…' : '导出我的记录' }}
      </button>
      <!-- 提示行只放文件名，完整目录挂在 title 上；导出的目录不在"输出文件夹"里，
           所以单独给一个入口，不然员工只知道"导出了"，找不到文件 -->
      <span v-if="exportMsg" class="export-msg" :title="exportDir || exportMsg">{{ exportMsg }}</span>
      <button v-if="exportDir" class="link" :title="exportDir" @click="openExportsDir">打开所在文件夹</button>
      <span class="spacer" />
      <a
        class="link"
        role="button"
        tabindex="0"
        @click="openOutDir"
        @keydown.enter.prevent="openOutDir"
        @keydown.space.prevent="openOutDir"
      >打开输出文件夹</a>
    </div>

    <HistoryLightbox v-if="viewing" :item="viewing" @close="viewing = null" @open-output="openOutDir" />
  </div>
</template>
