<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, type ClientConfig, type ExportResult } from '../api/sidecar'
import { splitErrorText } from '../utils/errorText'
import { useToast } from '../composables/useToast'
import { copyText } from '../utils/clipboard'
import AppIcon from './AppIcon.vue'
import { Copy, Image } from 'lucide-vue-next'

/**
 * 投稿页「生成状态 → 结果」条：
 * 生成中是一行提醒（心跳过期 / 可取消），结束后压成一行结果条，
 * 成功且带 PS 警告时折叠成一行计数，点开才看详情。
 */
const props = defineProps<{
  busy: boolean
  heartbeatStale: boolean
  cancelVisible: boolean
  result: ExportResult | null
  previous?: boolean
  edited?: boolean
  /** 打开文件夹的兜底目录（结果条失败态也会用到输出目录） */
  config: ClientConfig | null
  progressPct?: number
}>()
const emit = defineEmits<{ retry: [] }>()

const { toast } = useToast()
// 结果条里的注意事项、长错误默认收起，点展开；换一次结果就收回
const warnOpen = ref(false)
const errorOpen = ref(false)
// 结果条元素：成功后由 RecordForm 调 reveal() 把它滚进可视区
const rbarEl = ref<HTMLElement | null>(null)
function reveal() {
  rbarEl.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
}
defineExpose({ reveal })
watch(
  () => props.result,
  () => {
    warnOpen.value = false
    errorOpen.value = false
  },
)

/** 结果条右侧的同步状态：区分已同步/待补传/未同步（死信或未入队），
 * 不再一律叫"已存本地"——死信和未入队的记录根本不会自动补传。 */
const syncChip = computed(() => {
  const r = props.result
  if (!r || !r.ok) return { label: '', cls: 'warn' }
  if (r.uploaded) return { label: '已同步', cls: 'ok' }
  if (r.syncing) return { label: '同步中', cls: 'warn' }
  if (r.duplicate) return { label: '服务器保留原图', cls: 'warn' }
  if (r.dead_lettered) return { label: '需处理', cls: 'warn' }
  if (r.queued) return { label: '待上传', cls: 'warn' }
  return { label: '未同步', cls: 'warn' }
})

const imageBusy = ref(false)
const folderBusy = ref(false)
async function useImage(action: 'open' | 'copy') {
  if (imageBusy.value || !props.result?.ok || !props.result.task_id) return
  imageBusy.value = true
  try {
    const res = await api.useImage(props.result.task_id, action)
    if (!res.ok) toast(res.error || '成品操作失败', 'error')
    else if (action === 'copy') toast('已复制成品图片', 'success')
  } catch {
    toast('无法操作成品，请打开成品文件夹核对', 'error')
  } finally {
    imageBusy.value = false
  }
}

async function openFolder() {
  if (folderBusy.value) return
  const path = props.result?.image_path || props.config?.output_dir || ''
  if (!path) return toast('无法打开文件夹，请检查成品保存目录', 'error')
  folderBusy.value = true
  try {
    const res = await api.openFolder(path)
    if (!res.ok) toast(res.error || '无法打开文件夹，请检查成品保存目录', 'error')
  } catch {
    toast('无法打开文件夹，请检查成品保存目录', 'error')
  } finally {
    folderBusy.value = false
  }
}

/**
 * 结果条失败时只有一行位置，所以分两层：
 * 行内给摘要（剥掉错误码与英文技术词），原文进 title 与展开区。
 * 不能直接把这行留给后端原文：员工看到的第一眼是「PS COM error 0x80004005」，
 * 而真正能自救的那半句在尾部被省略号吃掉了。
 */
const failText = computed(() => splitErrorText(props.result && !props.result.ok ? props.result.error : ''))

async function copyError(error: string) {
  const ok = await copyText(error)
  toast(ok ? '错误详情已复制，可直接发给主管' : '复制失败，请手动选择错误文字', ok ? 'success' : 'error')
}

/** 复制成品路径：剪贴板不可用时由 copyText 内部退回调 + 选中 */
async function copyPath() {
  if (!props.result?.ok) return
  const ok = await copyText(props.result.image_path)
  toast(ok ? '路径已复制' : '复制失败，请手动复制', ok ? 'success' : 'error')
}
</script>

<template>
  <!-- 生成中只留一行关键警告；心跳过期时追加一句。
       配置缺项不在这里重复：那句话就在主按钮上（缺姓名时按钮变成「去配置：姓名」），
       同一个窗口里两处说一件事只会让 360px 更挤。 -->
  <div v-if="busy" class="busy-line" role="status">
    <svg class="bl-spin" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
      <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-dasharray="26 14" stroke-linecap="round" />
    </svg>
    生成中请不要关闭软件或操作 Photoshop<span v-if="heartbeatStale">，耗时比平时长，请确认 PS 未卡在对话框</span>
    <span v-if="cancelVisible"> · 等太久可以点下方按钮取消</span>
  </div>
  <div v-if="busy" class="task-progress" aria-hidden="true"><span :style="{ width: `${props.progressPct ?? 0}%` }" /></div>

  <!-- 结果条：成功/失败都压成一行，注意事项折叠 -->
  <div v-if="result" ref="rbarEl" class="rbar" :class="result.ok ? 'ok' : 'fail'" role="status">
    <template v-if="result.ok">
      <span class="rb-ico">
        <AppIcon name="check" :size="12" />
      </span>
      <span
        class="rb-name"
        role="button"
        tabindex="0"
        :title="`${result.image_name}（点击复制路径）`"
        @click="copyPath"
        @keydown.enter.prevent="copyPath"
        @keydown.space.prevent="copyPath"
      >{{ result.image_name }}</span>
      <span v-if="previous" class="rb-meta">上次生成</span>
      <span v-else class="rb-meta">{{ (result.duration_ms / 1000).toFixed(1) }}s</span>
      <span class="rb-sync" :class="syncChip.cls" :title="result.ok ? result.upload_message : ''">
        {{ syncChip.label }}
      </span>
      <template v-if="result.task_id">
        <button class="rb-btn" title="打开本机成品" aria-label="打开本机成品" :disabled="imageBusy" @click="useImage('open')"><Image :size="14" /></button>
        <button class="rb-btn" :title="previous && edited ? '稿件已改变，请先生成当前稿件' : '复制成品图片'"
          :aria-label="previous && edited ? '稿件已改变，请先生成当前稿件' : '复制成品图片'"
          :disabled="imageBusy || (previous && edited)" @click="useImage('copy')"><Copy :size="14" /></button>
      </template>
      <button class="rb-btn" title="打开成品文件夹" aria-label="打开成品文件夹" :disabled="folderBusy" @click="openFolder">
        <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round">
          <path d="M1.8 4.2a1 1 0 011-1h3.4l1.6 1.8h5.4a1 1 0 011 1v6a1 1 0 01-1 1h-10a1 1 0 01-1-1v-7.8z" />
        </svg>
      </button>
    </template>
    <template v-else>
      <span class="rb-ico">!</span>
      <span class="rb-msg" :title="failText.detail">{{ result.unsettled && result.image_path ? '已出图，记录待保存' : result.uncertain ? '结果未知，请核对' : failText.summary }}</span>
      <button
        class="rb-btn rb-detail-toggle"
        :title="errorOpen ? '收起完整错误' : '展开完整错误'"
        :aria-label="errorOpen ? '收起完整错误' : '展开完整错误'"
        :aria-expanded="errorOpen"
        @click="errorOpen = !errorOpen"
      >
        <AppIcon :name="errorOpen ? 'chevron-up' : 'chevron-down'" :size="12" :stroke="1.5" />
      </button>
      <button v-if="result.uncertain || (result.unsettled && result.image_path)" class="link" :disabled="folderBusy" @click="openFolder">打开成品文件夹</button>
      <button v-else class="rb-btn" title="关闭错误提示" aria-label="关闭错误提示" @click="emit('retry')">
        <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
          <path d="M3 3l10 10M13 3L3 13" />
        </svg>
      </button>
    </template>
  </div>

  <!-- 失败原文可能很长（COM/PS/路径/错误码），单行省略只适合摘要；
       展开后可选中、可复制，员工报障不必照着 title 手抄。 -->
  <div v-if="result && !result.ok && errorOpen" class="rb-error-detail">
    <span class="rb-error-label">原始错误信息（可复制给主管）</span>
    <div class="rb-error-full">{{ result.error }}</div>
    <button class="link rb-copy-error" type="button" @click="copyError(result.error)">复制错误详情</button>
  </div>

  <!-- 成功但带 PS 警告：折叠成一行计数，点开才看详情。
       警告 / 展开方向均为统一描边图标（20px 栅格），不用字符符号。 -->
  <div v-if="result?.ok && result.warnings.length" class="rbar-warn">
    <button class="rw-toggle" type="button" :aria-expanded="warnOpen"
      :aria-label="`${warnOpen ? '收起' : '展开'} ${result.warnings.length} 条注意事项`"
      @click="warnOpen = !warnOpen">
      <AppIcon name="alert-tight" :size="20" aria-hidden="true" />
      {{ result.warnings.length }} 条注意事项
      <AppIcon v-if="warnOpen" name="chevron-up" :size="20" aria-hidden="true" />
      <AppIcon v-else name="chevron-down" :size="20" aria-hidden="true" />
    </button>
    <ul v-if="warnOpen">
      <li v-for="w in result.warnings" :key="w">{{ w }}</li>
    </ul>
  </div>
</template>
