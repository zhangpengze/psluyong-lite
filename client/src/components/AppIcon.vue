<script setup lang="ts">
import { computed } from 'vue'

/**
 * 统一图标栅格：只认 12 / 14 / 16 / 20 四档，传入其它值（含缺省）一律回落到 16。
 *
 * 收进来的都是「同一份几何数据在多处复用」的图标；几何不同的近似图形（例如三种
 * 不同坐标的叉号、两种不同半径的太阳）不合并——合并等于悄悄改形，它们仍留在
 * 各自组件里内联，只把尺寸改对。
 *
 * 几何数据逐字搬自原有内联 SVG，viewBox 固定 0 0 16 16 不动。
 * 呈现属性策略：原件写在子元素上的 fill / stroke / stroke-width / stroke-linecap /
 * stroke-linejoin 原样留在子元素上；只有需要按调用处覆盖线宽的图标才把 stroke-width
 * 提到根节点，供 stroke prop 覆盖。这样不依赖「继承猜测」，视觉与原件完全等价。
 *
 * 尺寸只用 width / height 属性，不新增 CSS 类、不写 <style> 块。
 */
type IconName =
  | 'search'
  | 'close'
  | 'check'
  | 'check-circle'
  | 'alert'
  | 'alert-tight'
  | 'chevron-up'
  | 'chevron-down'

const props = defineProps<{
  name: IconName
  /** 只允许 12 / 14 / 16 / 20，其它值（含缺省）回落到 16 */
  size?: number
  /** 覆盖根节点 stroke-width（用于同一图形在不同容器里线宽不同的情形） */
  stroke?: number
}>()

const SIZES: readonly number[] = [12, 14, 16, 20]
/** 只有四档落在栅格上，其余值（含 undefined）回落 16 */
const resolved = computed<number>(() => (props.size && SIZES.includes(props.size) ? props.size : 16))

const ROOTS: Record<IconName, Record<string, string | number>> = {
  // 原件（HistoryPanel 搜索框）：根节点带线宽 1.4，子元素无属性
  search: { fill: 'none', stroke: 'currentColor', 'stroke-width': 1.4, 'stroke-linecap': 'round' },
  // 叉号：子元素各带 stroke / stroke-linecap，线宽由根节点给（默认 1.8，清空搜索处用 1.6）
  close: { 'stroke-width': 1.8 },
  // 勾号：原件属性全在子元素上，这里不做根节点覆盖（调用处均不传 stroke）
  check: {},
  'check-circle': {},
  // 警告三角（宽底）：三处调用的线宽不同（1.4 / 1.3），提到根节点供 stroke 覆盖
  alert: { fill: 'none', stroke: 'currentColor', 'stroke-width': 1.4, 'stroke-linejoin': 'round' },
  'alert-tight': {},
  // 折叠箭头：原件 path 自带整套属性，这里提到根节点只为支持线宽覆盖（默认 1.6）
  'chevron-up': {
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': 1.6,
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
  },
  'chevron-down': {
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': 1.6,
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
  },
}

const svgAttrs = computed(() => {
  const attrs: Record<string, string | number> = { ...ROOTS[props.name] }
  if (props.stroke) attrs['stroke-width'] = props.stroke
  return attrs
})
</script>

<template>
  <svg :width="resolved" :height="resolved" viewBox="0 0 16 16" v-bind="svgAttrs">
    <!-- 放大镜：搜索框输入区 / 「筛得一条不剩」空态 -->
    <template v-if="name === 'search'">
      <circle cx="7" cy="7" r="4.2" />
      <line x1="10.2" y1="10.2" x2="13.6" y2="13.6" />
    </template>

    <!-- 叉号：清掉日期 / 清空搜索词 -->
    <template v-else-if="name === 'close'">
      <line x1="3.5" y1="3.5" x2="12.5" y2="12.5" stroke="currentColor" stroke-linecap="round" />
      <line x1="12.5" y1="3.5" x2="3.5" y2="12.5" stroke="currentColor" stroke-linecap="round" />
    </template>

    <!-- 勾号：结果条成功态（粗线、无框，叠在有色圆底上） -->
    <template v-else-if="name === 'check'">
      <path
        d="M5 8.2l2.1 2.1 4-4.2"
        fill="none"
        stroke="currentColor"
        stroke-width="2.2"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </template>

    <!-- 带圈勾号：toast 成功态（圆 1.3、勾 1.5） -->
    <template v-else-if="name === 'check-circle'">
      <circle cx="8" cy="8" r="6.6" fill="none" stroke="currentColor" stroke-width="1.3" />
      <path
        d="M5 8.2l2.1 2.1 4-4.2"
        fill="none"
        stroke="currentColor"
        stroke-width="1.5"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </template>

    <!-- 警告三角（宽底 2.2→13.4）：确认框标题 / toast 警告。
         原件里三角形是 1.4（toast 处 1.3）、竖线固定 1.4，所以线宽只写在竖线上，
         三角形走根节点的 stroke-width（可被 stroke prop 覆盖），两边都逐字对得上。 -->
    <template v-else-if="name === 'alert'">
      <path d="M8 2.2L14.6 13.4H1.4z" />
      <line x1="8" y1="6.2" x2="8" y2="9.6" stroke-width="1.4" stroke-linecap="round" />
      <circle cx="8" cy="11.6" r="0.9" fill="currentColor" stroke="none" />
    </template>

    <!-- 警告三角（窄底 1.6→12.8）：结果条注意事项 / PS 未识别 -->
    <template v-else-if="name === 'alert-tight'">
      <path d="M8 1.6l6.4 11.2H1.6z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
      <path d="M8 6v3.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
      <circle cx="8" cy="11.4" r="0.85" fill="currentColor" />
    </template>

    <!-- 折叠箭头：展开/收起的成对状态 -->
    <template v-else-if="name === 'chevron-up'">
      <path d="M4 10l4-4 4 4" />
    </template>
    <template v-else-if="name === 'chevron-down'">
      <path d="M4 6l4 4 4-4" />
    </template>
  </svg>
</template>
