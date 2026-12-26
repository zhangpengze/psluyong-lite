<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { FileImage, Upload, Trash2, Search, X } from 'lucide-vue-next'
import { api, type TemplateItem } from '../../api/sidecar'
import { useConfirm } from '../../composables/useConfirm'
import { useToast } from '../../composables/useToast'
import { errorToastText } from '../../utils/errorText'

/** 设置 · 模板分组：PSD 导入（点选 + 拖拽）、列表与删除 */
const props = defineProps<{
  templateDir?: string
  templateWarning?: string
  templateError?: string
  templatesLoaded?: boolean
  templates: TemplateItem[]
  journalPresets?: string[]
}>()
const search = ref('')
const searchInput = ref<HTMLInputElement | null>(null)
const filtered = computed(() => props.templates.filter(t => t.name.toLowerCase().includes(search.value.trim().toLowerCase())))
const emit = defineEmits<{ 'templates-changed': [] ; 'presets-changed': [string[]] }>()

const { confirm } = useConfirm()
const { toast } = useToast()

const uploading = ref(false)
const removing = ref('')
const openingDir = ref(false)
const presetInput = ref('')
const presetError = ref('')
const saving = ref('')
/** 正在增删改的期刊预设：服务端改名要先同步身份，期间不能重复提交 */
const presetBusy = ref(false)
/** 点名称就地改名：只记录正在编辑的那条，Esc 放弃，回车/失焦提交 */
const editingPreset = ref('')
const presetEditInput = ref<HTMLInputElement | null>(null)
const dragging = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const mutating = computed(() => uploading.value || !!removing.value)
const journalOptions = computed(() => {
  const names = new Set(props.journalPresets ?? [])
  for (const t of props.templates) if (t.journal) names.add(t.journal)
  return [...names].sort((a, b) => a.localeCompare(b, 'zh-CN'))
})

function flash(text: string, type: 'success' | 'warning' | 'error' = 'success') {
  // error 走两层文案：摘要在前，后端原文（含错误码/路径）在后，可选中复制
  toast(type === 'error' ? errorToastText(text) : text, type)
}

// ---------- PSD 导入：按钮选择 + 拖拽 ----------
function pickFiles() {
  if (!mutating.value) fileInput.value?.click()
}

async function uploadFiles(files: File[]) {
  if (mutating.value) return
  const psd = files.filter((f) => f.name.toLowerCase().endsWith('.psd'))
  if (psd.length < files.length) {
    flash(`已忽略 ${files.length - psd.length} 个非 PSD 文件`, 'warning')
  }
  if (!psd.length) return

  uploading.value = true
  try {
    const res = await api.uploadTemplates(psd)
    if (!res.ok && !res.errors?.length) {
      flash('导入失败，请检查模板目录后重试', 'error')
      return
    }
    emit('templates-changed')
    if (res.saved.length) search.value = ''
    if (res.errors?.length) {
      flash(`已导入 ${res.saved.length} 个；${res.errors.join('；')}`, res.saved.length ? 'warning' : 'error')
    } else {
      flash(`已导入 ${res.saved.length} 个模板`, 'success')
    }
  } catch (e) {
    flash(e instanceof Error ? e.message : '导入失败', 'error')
  } finally {
    uploading.value = false
  }
}

/**
 * 期刊预设增删改。返回是否成功，供调用方决定要不要清空输入框。
 *
 * 原来这里是 fire-and-forget：新增时无论成败都执行 `presetInput = ''`，
 * 失败（重名、服务端改名同步失败、本机配置写不进去）后用户刚打的字
 * 就没了，只剩一行错误提示，得重新输一遍。改名同理：输入框保留着
 * 新名字，而列表里还是旧名字，看起来像"改成功了但没生效"。
 */
async function changePreset(action: 'add' | 'rename' | 'remove', name = '', old = ''): Promise<boolean> {
  if (presetBusy.value) return false
  presetBusy.value = true
  try {
    const res = await api.journalPreset(action, name, old)
    if (!res.ok) {
      presetError.value = res.error || '期刊预设操作失败'
      flash(presetError.value, 'error')
      return false
    }
    presetError.value = ''
    emit('presets-changed', res.presets ?? [])
    emit('templates-changed')
    return true
  } catch (e) {
    presetError.value = e instanceof Error ? e.message : '期刊预设操作失败'
    flash(presetError.value, 'error')
    return false
  } finally {
    presetBusy.value = false
  }
}

async function addPreset() {
  const name = presetInput.value.trim()
  if (!name) return
  if (await changePreset('add', name)) presetInput.value = ''
}

/** 改名失败时把输入框还原成原名，避免"框里是新名、列表是旧名"的错觉 */
async function renamePreset(event: Event, old: string) {
  const input = event.target as HTMLInputElement
  const name = input.value.trim()
  if (!name || name === old) {
    input.value = old
    return
  }
  if (!await changePreset('rename', name, old)) input.value = old
}

async function startEditPreset(name: string) {
  if (presetBusy.value) return
  editingPreset.value = name
  await nextTick()
  presetEditInput.value?.focus()
  presetEditInput.value?.select()
}

async function commitEditPreset(event: Event, old: string) {
  // 回车触发 blur 后这里只会进一次；Esc 已清掉标记，blur 再进来直接跳过
  if (editingPreset.value !== old) return
  editingPreset.value = ''
  await renamePreset(event, old)
}

function cancelEditPreset() {
  editingPreset.value = ''
}

async function saveTemplate(item: TemplateItem, journal: string, show: boolean) {
  if (mutating.value || saving.value) return
  // 没有所属期刊时后端必然拒绝。原来这里直接 return，勾选框会先被浏览器
  // 打上勾再被下一轮列表刷新抹掉，员工看到的是"勾了又自己取消"。
  if (!journal) {
    flash(`请先为「${item.name}」选择所属期刊，再设置是否展示`, 'warning')
    emit('templates-changed')
    return
  }
  saving.value = item.filename
  try {
    const res = await api.saveTemplateSettings(item.filename, journal, show)
    if (!res.ok) {
      flash(res.error || '保存模板设置失败', 'error')
      return
    }
    emit('templates-changed')
  } catch (e) {
    flash(e instanceof Error ? e.message : '保存模板设置失败', 'error')
  } finally {
    saving.value = ''
  }
}

function onPickFiles(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = '' // 允许连续选同一个文件
  void uploadFiles(files)
}

function onDragOver(e: DragEvent) {
  e.preventDefault()
  dragging.value = !mutating.value
}
function onDragLeave() {
  dragging.value = false
}
function onDrop(e: DragEvent) {
  e.preventDefault()
  dragging.value = false
  const files = Array.from(e.dataTransfer?.files ?? [])
  if (files.length) void uploadFiles(files)
}

async function removeTemplate(item: TemplateItem) {
  if (mutating.value) return
  removing.value = item.filename
  try {
    const ok = await confirm({
      title: '删除模板文件',
      message: `将从模板目录删除「${item.name}」。${props.templateDir ? '目录为 ' + props.templateDir + '。' : ''}使用此目录的同事也将无法使用该模板。已生成的图片会保留。`,
      danger: true,
      confirmText: '删除文件',
    })
    if (!ok) return
    try {
      const res = await api.deleteTemplate(item.filename)
      if (res.ok) {
        emit('templates-changed')
        flash(`已删除「${item.name}」`, 'success')
      } else {
        flash(res.error || '删除失败', 'error')
      }
    } catch (e) {
      flash(e instanceof Error ? e.message : '删除失败', 'error')
    }
  } finally {
    removing.value = ''
  }
}

async function openDir() {
  if (openingDir.value) return
  openingDir.value = true
  try {
    const res = await api.openTemplateDir()
    if (!res.ok) flash(res.error || '打开目录失败', 'error')
  } catch (e) {
    flash(e instanceof Error ? e.message : '打开目录失败', 'error')
  } finally {
    openingDir.value = false
  }
}

function sizeText(bytes: number) {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.round(bytes / 1024)} KB`
}
</script>

<template>
  <input ref="fileInput" class="file-input" type="file" accept=".psd" multiple tabindex="-1" aria-hidden="true" @change="onPickFiles" />
  <div
    class="dropzone"
    :class="{ drag: dragging }"
    role="button"
    :aria-busy="uploading"
    :aria-disabled="mutating"
    :tabindex="mutating ? -1 : 0"
    @click="pickFiles"
    @keydown.enter="pickFiles"
    @keydown.space.prevent="pickFiles"
    @dragover="onDragOver"
    @dragleave="onDragLeave"
    @drop="onDrop"
  >
    <span class="dz-ico">
      <Upload :size="16" />
    </span>
    <span>{{ uploading ? '导入中…' : '选择或拖入 PSD 文件，导入模板目录' }}</span>
  </div>

  <p class="hint mt-2">为每个 PSD 选择所属期刊。勾选“展示”后才会出现在主界面的期刊下拉菜单；PSD 名称显示为“期刊时间”。</p>
  <section class="journal-presets" aria-label="期刊预设">
    <div class="journal-presets-head"><b>期刊预设</b><span>这里添加的期刊会出现在下面的“所属期刊”下拉框</span></div>
    <form class="journal-preset-add" @submit.prevent="addPreset">
      <input v-model="presetInput" maxlength="200" aria-label="新增期刊预设名称" placeholder="输入所属期刊名称">
      <button class="btn ghost sm" type="submit" :disabled="!presetInput.trim() || presetBusy">添加</button>
    </form>
    <div v-if="journalPresets?.length" class="journal-preset-list">
      <span v-for="name in journalPresets" :key="name" class="journal-preset-chip">
        <input v-if="editingPreset === name" ref="presetEditInput" :value="name" maxlength="200"
          :aria-label="`${name} 期刊预设名称`" :disabled="presetBusy"
          @keydown.enter.prevent="($event.target as HTMLInputElement).blur()"
          @keydown.esc.prevent="!$event.isComposing && cancelEditPreset()"
          @blur="commitEditPreset($event, name)">
        <button v-else class="journal-preset-name" type="button" :disabled="presetBusy"
          :aria-label="`${name} 期刊预设名称`" :title="`点击重命名「${name}」`"
          @click="startEditPreset(name)">{{ name }}</button>
        <button class="journal-preset-del" type="button" :disabled="presetBusy"
          :title="`删除期刊预设「${name}」`" :aria-label="`删除期刊预设 ${name}`"
          @click="changePreset('remove', '', name)">
          <X :size="12" />
        </button>
      </span>
    </div>
    <div v-else class="hint">还没有期刊预设，先添加“中国烹饪”等所属期刊。</div>
    <p v-if="presetError" class="result warn" role="alert">{{ presetError }}</p>
  </section>
  <div v-if="templateError" class="result warn mt-2" role="alert">
    期刊列表加载失败：{{ templateError }}
    <button type="button" class="link" @click="emit('templates-changed')">重新加载</button>
  </div>
  <div v-else-if="templateWarning" class="result warn mt-2" role="status">
    {{ templateWarning }}
    <button type="button" class="link" @click="emit('templates-changed')">重新检查</button>
  </div>
  <template v-if="templates.length">
    <div class="search mt-3">
      <Search class="s-ico" :size="14" />
      <input ref="searchInput" v-model="search" type="text" aria-label="搜索期刊时间" placeholder="搜索期刊时间"
        @keydown.esc="!$event.isComposing && (search = '')" />
      <button v-if="search" class="s-clear" title="清空搜索" aria-label="清空搜索" @click="search = ''; searchInput?.focus()">
        <X :size="14" />
      </button>
    </div>
    <div v-if="!filtered.length" class="hint mt-2" role="status">没有匹配的期刊</div>
    <div v-else class="tpl-list mt-2">
    <div v-for="t in filtered" :key="t.id" class="tpl-row tpl-row-configured">
      <span class="tpl-preview" aria-hidden="true">
        <FileImage :size="16" />
        <img :src="api.templateThumbnail(t.id)" loading="lazy" alt="" @error="($event.target as HTMLImageElement).hidden = true" />
      </span>
      <span class="tpl-name" :title="t.name">{{ t.name }}</span>
      <span class="tpl-size">{{ sizeText(t.size) }}</span>
      <select class="tpl-journal" :value="t.journal || ''" :disabled="!!saving || mutating || !!removing"
        :aria-label="`${t.name} 所属期刊`" @change="saveTemplate(t, ($event.target as HTMLSelectElement).value, t.show !== false)">
        <option value="" disabled>选择所属期刊</option>
        <option v-for="name in journalOptions" :key="name" :value="name">{{ name }}</option>
        <option v-if="t.journal && !journalOptions.includes(t.journal)" :value="t.journal">{{ t.journal }}</option>
      </select>
      <label class="tpl-show"><input type="checkbox" :checked="t.show !== false" :disabled="!!saving || mutating"
        @change="saveTemplate(t, t.journal || '', ($event.target as HTMLInputElement).checked)"> 展示</label>
      <button
        class="tpl-del"
        :disabled="mutating"
        :title="removing === t.filename ? '正在删除…' : `删除模板文件「${t.name}」`"
        :aria-label="removing === t.filename ? `正在删除模板文件 ${t.name}` : `删除模板文件 ${t.name}`"
        @click="removeTemplate(t)"
      >
        <Trash2 :size="14" />
      </button>
    </div>
    </div>
  </template>
  <div v-else-if="!templatesLoaded && !templateError" class="hint mt-2" role="status">正在读取本机模板…</div>
  <div v-else-if="templatesLoaded && !templateError && !templateWarning" class="hint mt-2">还没有模板，先导入一个 PSD 吧</div>

  <div class="tpl-foot">
    <button type="button" class="link" :disabled="openingDir" @click="openDir">
      {{ openingDir ? '正在打开…' : '打开模板目录' }}
    </button>
  </div>
</template>
