<script setup lang="ts">
import type { ClientConfig } from '../../api/sidecar'
defineProps<{ form: ClientConfig; previewing?: boolean }>()
const emit = defineEmits<{ preview: [] }>()
</script>
<template>
  <div class="field">
    <div class="setting-head"><span class="field-label" id="notice-enabled-label">生成结果提示</span><label class="switch"><input v-model="form.notice_enabled" type="checkbox" aria-labelledby="notice-enabled-label" /><span class="sw" /><span class="switch-state">{{ form.notice_enabled ? '开' : '关' }}</span></label></div>
    <div class="hint">出图后在所选位置显示结果，不影响继续录入。</div>
  </div>
  <div class="field" :class="{ disabled: !form.notice_enabled }"><label for="notice-position">提示位置</label><select id="notice-position" v-model="form.notice_position" :disabled="!form.notice_enabled"><option value="center">屏幕中央</option><option value="top">屏幕顶部</option><option value="bottom_right">右下角</option></select></div>
  <div class="field" :class="{ disabled: !form.notice_enabled }"><label for="notice-duration">显示时长</label><select id="notice-duration" v-model.number="form.notice_duration_ms" :disabled="!form.notice_enabled"><option :value="2500">2.5 秒</option><option :value="3800">3.8 秒</option><option :value="5000">5 秒</option><option :value="8000">8 秒</option></select></div>
  <div class="settings-preview"><strong>提示效果预览</strong><div class="preview-mini"><span>✓ 张三</span><b>录用成功</b></div><button type="button" class="btn ghost sm" :disabled="previewing" :aria-busy="previewing" @click="emit('preview')">{{ previewing ? '正在打开…' : '预览提示效果' }}</button></div>
</template>
