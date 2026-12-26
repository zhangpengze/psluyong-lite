<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ImagePlus, Settings, Upload, X } from 'lucide-vue-next'
import PartnerField from './PartnerField.vue'
import { useRecordValidation, AUTHOR_MAX, TITLE_MAX, type FormProps } from '../composables/useRecordValidation'
import { useExportTask } from '../composables/useExportTask'
import { useRecordDraft } from '../composables/useRecordDraft'
import RecordTaskStatus from './RecordTaskStatus.vue'
import { useRefill } from '../composables/useRefill'
import { useConfirm } from '../composables/useConfirm'
import type { ExportResult } from '../api/sidecar'

const props = defineProps<FormProps>()
const visibleTemplates = computed(() =>
  props.templates.filter((item) => item.show !== false && (item.journal === undefined || !!item.journal)),
)

const emit = defineEmits<{ exported: [result: ExportResult, snapshot?: ExportResult['snapshot'], source?: 'generated' | 'delivery']; 'busy-change': [boolean]; 'need-settings': []; progress: [string]; fold: []; attention: []; 'partners-changed': [string[]] }>()

// 长度上限与参考项目一致：PS 文本图层放不下太长的文字，超出会被截断难发现

const templateId = ref('')
const partner = ref('')
const author = ref('')
const title = ref('')
const statusRef = ref<InstanceType<typeof RecordTaskStatus> | null>(null)
const authorInput = ref<HTMLInputElement | null>(null)
const titleInput = ref<HTMLTextAreaElement | null>(null)
const { confirm } = useConfirm()
async function clearFields() {
  if (busy.value || !(author.value || title.value)) return
  if (!await confirm({ title: '清空作者和标题？', message: '期刊和合作代理将保留。', confirmText: '清空' })) return
  if (busy.value) return
  author.value = ''
  title.value = ''
  authorInput.value?.focus()
}

function nearLimit(n: number, max: number): boolean {
  return n >= max * 0.8
}


// ---------- 草稿与上次组合：中途关掉软件也能接着填 ----------
const { clearDraft, inheritedPartner, templateMissing, onTemplateChange, onRefill } = useRecordDraft({
  templateId,
  partner,
  author,
  title,
  config: () => props.config,
  templates: () => visibleTemplates.value,
  templatesLoaded: () => props.templatesLoaded,
  focusAuthor: () => authorInput.value?.focus(),
})

// ---------- 生成任务（提交 / 轮询 / 取消的全生命周期在 useExportTask 里） ----------
const task = useExportTask({
  templateId,
  templates: () => visibleTemplates.value,
  author,
  title,
  partner,
  config: () => props.config,
  canStart: () => canSubmit.value,
  onExported: (exportResult, snapshot) => {
    inheritedPartner.value = !!partner.value
    emit('exported', exportResult, snapshot, 'generated')
    clearDraft()
  },
  scrollResult: async () => {
    await nextTick()
    statusRef.value?.reveal()
  },
  focusAuthor: () => {
    nextTick(() => authorInput.value?.focus())
  },
})
// 模板/按钮里要用的引用解构到顶层（模板只对顶层绑定做 ref 解包）
const { busy, result, elapsed, heartbeatStale, cancelVisible, canCancel, progressPct, phaseText, cancelling } = task
/**
 * 主按钮是否可点。
 *
 * 不能直接用 useRecordValidation 的 btnDisabled：它只看 busy/canCancel，
 * 而「取消确认框开着」时 busy 仍为 true、canCancel 已为 false，按钮虽然禁用，
 * 一旦 cancelling 复位（员工选了继续等待）又会短暂回到可点状态。
 * 这里把 recovering 也算进「任务进行中」，保证核对上次结果期间不会落到 submit()
 * 弹出「已有成品，仍要重新生成？」——那会让员工在上一次还没了结时重复出图。
 */
const primaryDisabled = computed(() => task.recovering.value || btnDisabled.value)
/** 任务进行中（含重启核对）：按钮只表达进度，不接受新的提交 */
const taskRunning = computed(() => busy.value || task.recovering.value)
defineExpose({ clearFields, refreshDelivery: task.refreshDelivery })
watch(result, (next, old) => {
  if (old && next && !busy.value && next.task_id === old.task_id) emit('exported', next, next.snapshot, 'delivery')
})
useRefill({ author, title, partner, templateId, onRefill, busy, templates: () => visibleTemplates.value, reset: task.retry })
watch([busy, elapsed], () => emit('progress', busy.value ? `生成 ${elapsed.value}s` : ''))
watch([busy, result], ([active, r]) => {
  if (active || task.recovering.value || !r) return
  if (r.ok) {
    // local=1 会先返回"本机已完成、后台同步中"，这不是异常，不能把主窗弹出来。
    // 等最终回执变成 uploaded 后，再由同一次 watch 决定是否自动收纳。
    if (r.uploaded && !r.warnings?.length) emit('fold')
    else if ((!r.syncing && !r.local_complete) || r.warnings?.length) emit('attention')
  } else if (!r.cancelled) {
    emit('attention')
  }
})

const { selectedTemplate, selectedTemplateExists, lengthError, canSubmit, needSetup, needTemplates,
  setupLabel, setupHint, btnDisabled, formHint, btnTitle } = useRecordValidation(
  props, templateId, author, title, partner, busy, canCancel, templateMissing,
)

/** 主按钮唯一入口：忙 -> 取消，配置缺/没模板 -> 去设置，否则 -> 提交 */
function onPrimary() {
  // 重启核对期间没有可取消的任务，也不该提交：直接忽略这次点击
  if (task.recovering.value) return
  if (busy.value) task.cancel()
  else if (needSetup.value || needTemplates.value) emit('need-settings')
  else task.submit()
}

/** 模板占位符说明：原来占一行 hint，现在挂在下拉框的 tooltip 上 */
const tplHint = computed(() => [
  selectedTemplate.value ? `期刊时间：${selectedTemplate.value.name}${selectedTemplate.value.journal ? ` · 所属期刊：${selectedTemplate.value.journal}` : ''}` : '请选择期刊',
  props.config && `「${props.config.author_placeholder}」→ 作者，「${props.config.title_placeholder}」→ 标题`,
].filter(Boolean).join('\n'))

// 生成中关窗要拦一下：把忙碌状态同步给外壳（App 再转给 Rust）
watch(busy, (v) => emit('busy-change', v))

/**
 * 输入框内 Enter = 提交。
 * 输入法组合态（拼音选词按 Enter 上屏）必须跳过，否则标题还没输完就生成了一张图。
 * e.keyCode === 229 是部分输入法在组合期间的上报方式，一并挡掉。
 *
 * 合作代理手填框的回车仅确认名称，不提交稿件。
 */
function onKeydown(e: KeyboardEvent) {
  if (e.key !== 'Enter' || e.ctrlKey || e.altKey || e.shiftKey || e.metaKey || e.repeat) return
  if (e.isComposing || e.keyCode === 229) return
  // 焦点在按钮上时回车由按钮自己处理，避免双触发
  const el = e.target as HTMLElement | null
  if (el === authorInput.value || el === titleInput.value) {
    e.preventDefault()
    if (!author.value.trim()) return authorInput.value?.focus()
    if (!title.value.trim()) return titleInput.value?.focus()
    task.submit()
  }
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <div class="stack">
    <div class="form-body">
      <!-- 模板 + 合作代理：选填字段同行各半宽，标签入框；占位符说明挂 tooltip -->
      <div class="row form-row">
        <select v-model="templateId" class="ctl" aria-label="选择期刊" required :title="tplHint" :disabled="busy || visibleTemplates.length === 0" @change="onTemplateChange">
          <option value="" disabled>
            {{ templateError ? '期刊加载失败' : visibleTemplates.length ? '请选择期刊 *' : templatesLoaded ? '暂无已展示期刊' : '加载期刊中…' }}
          </option>
          <option v-for="t in visibleTemplates" :key="t.id" :value="t.id">
            {{ t.name }}{{ t.journal ? ` · ${t.journal}` : '' }}
          </option>
        </select>
        <PartnerField v-model="partner" :partners="partners" :inherited="inheritedPartner" :disabled="busy"
          @update:model-value="inheritedPartner = false" @saved="emit('partners-changed', $event)" />
      </div>

      <!-- 字数角标仅在接近上限时出现（40/50、80/100），平时不占位置 -->
      <div class="ctl-wrap">
        <label for="record-author">作者</label>
        <input
          id="record-author"
          ref="authorInput"
          v-model="author"
          class="ctl"
          type="text"
          aria-label="作者"
          required
          autocomplete="off"
          :title="author"
          :aria-invalid="author.length > AUTHOR_MAX"
          :disabled="busy"
        />
        <button v-if="author && !busy" type="button" class="icon-btn field-clear" title="清空作者" aria-label="清空作者"
          @click="author = ''; authorInput?.focus()"><X :size="14" /></button>
        <span v-if="nearLimit(author.length, AUTHOR_MAX)" class="ctl-suffix" :class="{ over: author.length > AUTHOR_MAX }">
          {{ author.length }}/{{ AUTHOR_MAX }}
        </span>
      </div>

      <div class="ctl-wrap">
        <label for="record-title">标题</label>
        <textarea
          id="record-title"
          ref="titleInput"
          :value="title"
          @input="title = ($event.target as HTMLTextAreaElement).value.replace(/[\r\n]+/g, ' ')"
          class="ctl"
          :class="{ long: title.length > 15 }"
          rows="1"
          aria-label="标题"
          required
          autocomplete="off"
          :title="title"
          :aria-invalid="title.length > TITLE_MAX"
          :disabled="busy"
        />
        <button v-if="title && !busy" type="button" class="icon-btn field-clear" title="清空标题" aria-label="清空标题"
          @click="title = ''; titleInput?.focus()"><X :size="14" /></button>
        <span v-if="nearLimit(title.length, TITLE_MAX)" class="ctl-suffix" :class="{ over: title.length > TITLE_MAX }">
          {{ title.length }}/{{ TITLE_MAX }}
        </span>
      </div>

      <div class="form-foot">
        <!-- 生成状态 + 结果条 + 注意事项折叠（含打开文件夹 / 复制路径 / 重填） -->
        <RecordTaskStatus
          ref="statusRef"
          :busy="busy"
          :heartbeat-stale="heartbeatStale"
          :cancel-visible="cancelVisible"
          :result="result"
          :previous="task.previous.value"
          :edited="!!(author.trim() || title.trim())"
          :config="config"
          :progress-pct="progressPct"
          @retry="task.retry"
        />

        <div id="form-hint" class="form-hint" :class="templateMissing && formHint.trim() ? 'warn' : 'sr-only'" role="status">
          {{ formHint || ' ' }}
        </div>

        <button
          class="btn"
          :class="{ 'btn-cancel': cancelVisible, 'btn-setup': !busy && (needSetup || needTemplates) }"
          :disabled="primaryDisabled"
          :title="btnTitle || formHint.trim()" aria-describedby="form-hint"
          @click="onPrimary"
        >
          <span v-if="taskRunning" class="btn-fill" :style="{ transform: 'scaleX(' + (progressPct / 100) + ')' }" />
          <span v-if="!taskRunning && needSetup" class="btn-label">
            <Settings :size="15" />
            {{ setupLabel }}
          </span>
          <span v-else-if="!taskRunning && needTemplates" class="btn-label">
            <Upload :size="15" />
            导入 PSD 模板
          </span>
          <span v-else-if="!taskRunning && task.needsCheck.value && !primaryDisabled" class="btn-label">
            <ImagePlus :size="15" />核对后重新生成
          </span>
          <span v-else-if="!taskRunning" class="btn-label">
            <ImagePlus :size="15" />
            生成录用
            <span v-if="primaryDisabled && !templateMissing" class="missing-hint" aria-hidden="true">{{ formHint }}</span>
          </span>
          <span v-else-if="cancelVisible" class="btn-label">
            <X :size="15" />
            {{ cancelling ? '正在取消…' : `取消生成 ${elapsed}s` }}
          </span>
          <span v-else class="btn-label">{{ phaseText() }} {{ elapsed }}s</span>
        </button>
      </div>
    </div>
  </div>
</template>
