<script setup lang="ts">
/**
 * 全局确认对话框渲染组件
 *
 * Esc = 取消；打开时焦点落在取消按钮（安全侧），Tab 只在弹窗内首尾循环。
 * 关闭后焦点还原给打开它的那个控件——组件在 App 启动时就挂载，打开瞬间
 * 才渲染出按钮，所以聚焦必须跟着 confirmState 走（放在 onMounted 里会因为
 * 那时按钮还不存在而一次都不生效）。焦点留在后台按钮上的后果是：再按一次
 * Enter 会重新触发后台动作（取消生成 / 删除模板 / 重试死信都被"回车重开"）。
 * 交互契约与 useConfirm 模块单例配合，见 useConfirm.ts。
 */
import { nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useConfirm } from '../composables/useConfirm'

const { confirmState, resolveConfirm } = useConfirm()
const cancelBtn = ref<HTMLButtonElement | null>(null)
const dialogEl = ref<HTMLElement | null>(null)
/** 打开前的焦点，关闭时还回去 */
let restoreFocus: HTMLElement | null = null

watch(
  () => confirmState.value,
  async (state) => {
    if (state) {
      // 旧弹窗被新的一次替换时（state 直接对象换对象）不要覆盖最开始的焦点
      if (!restoreFocus && document.activeElement instanceof HTMLElement) {
        restoreFocus = document.activeElement
      }
      await nextTick()
      cancelBtn.value?.focus()
    } else {
      restoreFocus?.focus()
      restoreFocus = null
    }
  },
)

function onKeydown(e: KeyboardEvent) {
  if (!confirmState.value) return
  if (e.key === 'Escape') {
    e.preventDefault()
    resolveConfirm(false)
    return
  }
  if (e.key !== 'Tab') return
  // 焦点别跑出遮罩：弹窗内可聚焦元素之间首尾循环
  const nodes = dialogEl.value?.querySelectorAll<HTMLElement>(
    'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
  )
  if (!nodes?.length) return
  const first = nodes[0]
  const last = nodes[nodes.length - 1]
  if (e.shiftKey && document.activeElement === first) {
    e.preventDefault()
    last.focus()
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault()
    first.focus()
  }
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  restoreFocus = null
})
</script>

<template>
  <div v-if="confirmState" class="modal-scrim" @click.self="resolveConfirm(false)">
    <div ref="dialogEl" class="modal" role="alertdialog" aria-modal="true" :aria-label="confirmState.title || '请确认'">
      <div class="m-title">
        <span class="m-ico">
          <svg viewBox="0 0 16 16" width="12" height="12">
            <path d="M8 2.2L14.6 13.4H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
            <line x1="8" y1="6.2" x2="8" y2="9.6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
            <circle cx="8" cy="11.6" r="0.9" fill="currentColor" stroke="none" />
          </svg>
        </span>
        {{ confirmState.title || '请确认' }}
      </div>
      <div class="m-msg">{{ confirmState.message }}</div>
      <div class="m-actions">
        <button ref="cancelBtn" class="btn ghost" @click="resolveConfirm(false)">
          {{ confirmState.cancelText || '取消' }}
        </button>
        <button class="btn" :class="{ danger: confirmState.danger }" @click="resolveConfirm(true)">
          {{ confirmState.confirmText || '确定' }}
        </button>
      </div>
    </div>
  </div>
</template>
