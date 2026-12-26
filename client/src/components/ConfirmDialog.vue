<script setup lang="ts">
/**
 * 全局确认对话框渲染组件
 *
 * Esc = 取消；打开时焦点落在取消按钮（安全侧），Tab 只在弹窗内首尾循环；
 * 危险弹窗里 Enter 被整体拦掉（确认只能点鼠标或空格），详见 onKeydown。
 * 关闭后焦点还原给打开它的那个控件——组件在 App 启动时就挂载，打开瞬间
 * 才渲染出按钮，所以聚焦必须跟着 confirmState 走（放在 onMounted 里会因为
 * 那时按钮还不存在而一次都不生效）。焦点留在后台按钮上的后果是：再按一次
 * Enter 会重新触发后台动作（取消生成 / 删除模板 / 重试死信都被"回车重开"）。
 * 交互契约与 useConfirm 模块单例配合，见 useConfirm.ts。
 */
import { nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useConfirm } from '../composables/useConfirm'
import AppIcon from './AppIcon.vue'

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

  // 回车绝不触发危险操作。
  //
  // 这里不是在防"焦点停在取消键上按回车"（那本来就该取消），而是防两个真实场景：
  //   1. 触发弹窗的那次回车（员工按着回车连击，弹窗刚出现下一拍就打进来了）；
  //   2. 键盘用户 Tab 到「删除/丢弃并关闭」后顺手回车——原生 button 会把 Enter
  //      当激活键，一次误触就删掉模板或丢弃未保存的设置。
  // 危险弹窗一律拦掉 Enter；键盘用户仍可用空格（button 的另一个原生激活键）确认，
  // 所以没有把只有键盘的同事挡在门外。
  if (e.key === 'Enter' && confirmState.value.danger) {
    e.preventDefault()
    return
  }

  if (e.key !== 'Tab') return
  const box = dialogEl.value
  if (!box) return
  // 焦点别跑出遮罩：弹窗内可聚焦元素之间首尾循环
  const nodes = box.querySelectorAll<HTMLElement>(
    'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
  )
  if (!nodes.length) return
  const first = nodes[0]
  const last = nodes[nodes.length - 1]
  // 兜底：焦点已经被别处抢走（脚本聚焦、浏览器把焦点丢给 body）时，
  // 先把它拽回弹窗，否则 Tab 会顺着后台页面走一圈再回来。
  if (!box.contains(document.activeElement)) {
    e.preventDefault()
    ;(e.shiftKey ? last : first).focus()
    return
  }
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
    <div
      ref="dialogEl"
      class="modal"
      :class="{ danger: confirmState.danger }"
      role="alertdialog"
      aria-modal="true"
      :aria-label="confirmState.title || '请确认'"
    >
      <div class="m-title">
        <span class="m-ico">
          <AppIcon name="alert" :size="12" />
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
