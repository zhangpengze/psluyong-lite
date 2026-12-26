<script setup lang="ts">
import { sampleFilename } from '../../utils/outputPreview'
import { computed } from 'vue'
import type { ClientConfig } from '../../api/sidecar'

/** 设置 · 生成分组：JPG 质量 / 命名规则 / 生成后清空 */
const props = defineProps<{
  form: ClientConfig
}>()
const FILENAME_OPTIONS = [
  { value: 'author', label: '作者姓名' },
  { value: 'author_title', label: '作者 + 标题' },
] as const
const filenameSample = computed(() => sampleFilename(props.form.filename_rule))
</script>

<template>
  <div class="field">
    <label for="generate-quality">JPG 质量（1-12）</label>
    <div class="slider-row">
      <input id="generate-quality" v-model.number="form.jpg_quality" type="range" min="1" max="12" step="1"
        :style="{ '--level': ((form.jpg_quality - 1) / 11) * 100 + '%' }" aria-label="JPG 质量（1-12）" />
      <span class="range-val">{{ form.jpg_quality }}</span>
    </div>
    <div class="hint">质量越高，文件越大。</div>
  </div>
  <div class="field">
    <label id="generate-filename-label">图片命名</label>
    <div class="chip-row" role="group" aria-labelledby="generate-filename-label">
      <button
        v-for="opt in FILENAME_OPTIONS"
        :key="opt.value"
        class="range-chip"
        :class="{ active: form.filename_rule === opt.value }"
        :aria-pressed="form.filename_rule === opt.value"
        @click="form.filename_rule = opt.value"
      >
        {{ opt.label }}
      </button>
    </div>
    <div class="settings-preview"><strong>文件名预览</strong><code>{{ filenameSample }}</code><small>同名时保留原图，新图自动编号</small><code>{{ filenameSample.replace('.jpg', '(2).jpg') }}</code><small>编号从 2 开始递增。</small></div>
  </div>
  <div class="field">
    <div class="setting-head">
      <span class="field-label" id="generate-clear-label">生成成功后清空作者和标题</span>
      <label class="switch">
        <input v-model="form.auto_clear" type="checkbox" aria-labelledby="generate-clear-label" />
        <span class="sw" />
        <span class="switch-state">{{ form.auto_clear ? '开' : '关' }}</span>
      </label>
    </div>
    <div class="hint">{{ form.auto_clear ? '期刊和合作代理将保留。' : '生成成功后保留全部录入内容。' }}</div>
  </div>
</template>
