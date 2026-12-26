<script setup lang="ts">
/**
 * 全局 toast 渲染容器
 *
 * 挂在 App.vue 根节点末尾；弹出用 useToast() 返回的 toast(text, type)。
 * 三型 + info，图标为线性 SVG（currentColor 着色）；普通提示 1.8 秒、错误 8 秒，
 * 鼠标悬停时暂停倒计时，给长错误留出阅读时间。
 */
import { useToast } from '../composables/useToast'
import AppIcon from './AppIcon.vue'

const { toasts, dismiss, pauseToast, resumeToast } = useToast()
</script>

<template>
  <transition-group name="toast" tag="div" class="toast-wrap">
    <div
      v-for="t in toasts"
      :key="t.id"
      class="toast"
      :class="t.type"
      :role="t.type === 'error' ? 'alert' : 'status'"
      tabindex="0"
      title="点击关闭提示"
      @mouseenter="pauseToast(t.id)"
      @mouseleave="resumeToast(t.id)"
      @click="dismiss(t.id)"
      @keydown.enter.prevent="dismiss(t.id)"
      @keydown.space.prevent="dismiss(t.id)"
    >
      <span class="t-ico">
        <AppIcon v-if="t.type === 'success'" name="check-circle" :size="14" />
        <AppIcon v-else-if="t.type === 'warning'" name="alert" :size="14" :stroke="1.3" />
        <svg v-else-if="t.type === 'error'" viewBox="0 0 16 16" width="14" height="14">
          <circle cx="8" cy="8" r="6.6" fill="none" stroke="currentColor" stroke-width="1.3" />
          <line x1="5.8" y1="5.8" x2="10.2" y2="10.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
          <line x1="10.2" y1="5.8" x2="5.8" y2="10.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
        </svg>
        <svg v-else viewBox="0 0 16 16" width="14" height="14">
          <circle cx="8" cy="8" r="6.6" fill="none" stroke="currentColor" stroke-width="1.3" />
          <line x1="8" y1="7.2" x2="8" y2="11" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
          <circle cx="8" cy="5" r="0.9" fill="currentColor" stroke="none" />
        </svg>
      </span>
      <span class="t-text">{{ t.text }}</span>
    </div>
  </transition-group>
</template>
