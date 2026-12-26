<script setup lang="ts">
import { computed, ref } from 'vue'
import { FolderOpen } from 'lucide-vue-next'
import { api, type ClientConfig } from '../../api/sidecar'
import { hasTauri, pickFolder } from '../../api/windowCtl'
import { useToast } from '../../composables/useToast'
import { validOutput, validBackup } from '../../utils/validate'
import { sampleFilename, samplePaths } from '../../utils/outputPreview'

const props = defineProps<{
  form: ClientConfig
  invalidField?: string
  /** 磁盘上已保存的配置：打开目录用它，不用正在编辑的表单值 */
  saved?: ClientConfig | null
}>()
const { toast } = useToast()
const picking = ref('')
const outputInvalid = computed(() => props.invalidField === 'output_dir' && !validOutput(props.form.output_dir))
const backupInvalid = computed(() => props.invalidField === 'backup_dir' && !validBackup(props.form))
// 分类目录用员工上次生成的合作代理与期刊（没有就用 sidecar 的兜底名），
// 写死示例名会让预览和真实落盘路径对不上。
const paths = computed(() => samplePaths(
  props.form,
  sampleFilename(props.form.filename_rule),
  new Date(),
  { partner: props.form.last_partner, journal: lastTemplateName.value },
))
/**
 * 备份路径最后一段用的是**期刊时间**（PSD 文件名去掉后缀），
 * 与 settler 传给 copy_to_backup 的 template_name 一致；不是「所属期刊」。
 * 模板 id 就是文件名（见 sidecar file_ops.list_local_templates）。
 */
const lastTemplateName = computed(() =>
  props.form.last_template_id.replace(/\.psd$/i, ''),
)

async function chooseDir(field: 'output_dir' | 'backup_dir') {
  if (!hasTauri()) return toast('请手动填写完整路径', 'info')
  if (picking.value) return
  picking.value = field
  try {
    const path = await pickFolder(field === 'output_dir' ? '选择成品保存目录' : '选择备份目录', props.form[field])
    if (path) props.form[field] = path
  } catch {
    toast('文件夹选择器打开失败，请手动填写完整路径', 'error')
  } finally { picking.value = '' }
}

/**
 * 打开已保存的目录，核对成品/备份是否真的写进去了。
 * 用磁盘上的值而不是表单里正在编辑的值：未保存的路径可能还不存在，
 * 打开它只会得到一个系统错误框。
 */
const opening = ref('')
async function openSavedDir(field: 'output_dir' | 'backup_dir') {
  if (opening.value) return
  const dir = (props.saved?.[field] ?? '').trim()
  if (!dir) return toast('请先保存目录设置', 'warning')
  opening.value = field
  try {
    const res = await api.openFolder(dir)
    if (!res.ok) toast(res.error || '打开文件夹失败，请手动打开', 'error')
  } catch {
    toast('打开文件夹失败，请手动打开', 'error')
  } finally {
    opening.value = ''
  }
}
</script>

<template>
  <div class="field">
    <label for="advanced-output-dir">成品保存目录</label>
    <div class="row center">
      <input id="advanced-output-dir" v-model="form.output_dir" type="text" spellcheck="false" autocomplete="off" aria-label="成品保存目录" data-focus-field="output_dir" placeholder="D:\期刊投稿" :class="{ 'input-error': outputInvalid }" :aria-invalid="outputInvalid" />
      <button type="button" class="btn ghost sm input-action-btn" :disabled="!!picking" @click="chooseDir('output_dir')">
        {{ picking === 'output_dir' ? '选择中…' : '选择…' }}
      </button>
      <button type="button" class="icon-btn" :disabled="!!opening || !saved?.output_dir"
        :title="opening === 'output_dir' ? '正在打开…' : '打开成品保存目录'" aria-label="打开成品保存目录"
        @click="openSavedDir('output_dir')"><FolderOpen :size="15" /></button>
    </div>
    <div v-if="outputInvalid" class="hint error">不是完整路径，应以盘符（如 D:\）开头；相对路径会导致导出失败</div>
    <div v-else class="hint">生成的成品图片保存在这里，修改后对下次生成生效</div>
  </div>
  <div class="field">
    <div class="setting-head">
      <span class="field-label" id="advanced-backup-label">成品自动备份</span>
      <label class="switch">
        <input v-model="form.backup_enabled" type="checkbox" aria-labelledby="advanced-backup-label" />
        <span class="sw" />
        <span class="switch-state">{{ form.backup_enabled ? '开' : '关' }}</span>
      </label>
    </div>
    <div class="hint">成功出图后，额外保存一份，按年 → 月 → 日 → 合作代理 → 期刊自动整理。</div>
    <div v-if="form.backup_enabled" class="backup-dir-wrap">
      <label for="advanced-backup-dir">备份目录</label>
      <div class="row center">
        <input id="advanced-backup-dir" v-model="form.backup_dir" type="text" spellcheck="false" autocomplete="off" aria-label="成品备份目录" data-focus-field="backup_dir" placeholder="D:\成品备份" :class="{ 'input-error': backupInvalid }" :aria-invalid="backupInvalid" />
        <button type="button" class="btn ghost sm input-action-btn" :disabled="!!picking" @click="chooseDir('backup_dir')">
          {{ picking === 'backup_dir' ? '选择中…' : '选择…' }}
        </button>
        <button type="button" class="icon-btn" :disabled="!!opening || !saved?.backup_dir"
          :title="opening === 'backup_dir' ? '正在打开…' : '打开备份目录'" aria-label="打开备份目录"
          @click="openSavedDir('backup_dir')"><FolderOpen :size="15" /></button>
      </div>
      <div v-if="backupInvalid" class="hint error">请输入完整路径，且不能与成品保存目录相同</div>
      <div v-else class="hint">备份失败不会影响出图和服务器上传。</div>
    </div>
  </div>
  <div class="settings-preview" aria-live="polite">
    <strong>保存效果预览</strong>
    <small>成品</small><code>{{ paths.output }}</code>
    <template v-if="form.backup_enabled"><small>自动备份</small><code>{{ paths.backup }}</code></template>
    <small>示例使用当天日期和模拟稿件。预览不会创建文件或目录。</small>
  </div>
</template>
