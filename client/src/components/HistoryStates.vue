<script setup lang="ts">
import { computed } from 'vue'
import { splitErrorText } from '../utils/errorText'
import AppIcon from './AppIcon.vue'

/**
 * 记录区的非列表态：加载骨架 / 服务器错误 / 一条没有 / 被筛没了。
 * 优先级与原先的 v-if 链一致：loading > error > 空列表 > 筛空。
 */
const props = defineProps<{
  loading: boolean
  error: string
  /** 服务端一条记录都没返回 */
  emptyTotal: boolean
  /** 有记录，但被关键词/下拉/日期筛得一条不剩 */
  emptyFiltered: boolean
  hasMore?: boolean
  /** 当前是否自定义区间（空态里提示"换个区间"用） */
  custom: boolean
  /** 快捷区间档位（非 all 时补一句提示） */
  range: string
  /** 未填写姓名时服务端会直接返回空列表，必须和"确实没有记录"区分开 */
  /** null = 配置尚未到达，不能误判为"未填姓名" */
  employeeName?: string | null
  /** 仅本机使用（未配置服务器）：空态文案不再引导"生成后自动出现在这里" */
  localOnly?: boolean
}>()
const emit = defineEmits<{ reload: []; 'clear-filters': []; 'need-settings': [] }>()

const hasError = computed(() => !props.loading && !!props.error)
/** 错误也分两层：标题行给人话，原文降级成下面的小字（仍可选、可复制） */
const errText = computed(() => splitErrorText(props.error))
const needsName = computed(
  () =>
    !props.loading &&
    !props.error &&
    props.emptyTotal &&
    props.employeeName != null &&
    !props.employeeName.trim(),
)
const isEmpty = computed(
  () => !props.loading && !props.error && props.emptyTotal && !needsName.value,
)
const isFiltered = computed(() => !props.loading && !props.error && !props.emptyTotal && props.emptyFiltered)
</script>

<template>
  <!-- 骨架屏：避免"正在加载…"白屏感 -->
  <div v-if="loading" class="card">
    <div class="skeleton">
      <div class="sk thumb" />
      <div class="sk lines">
        <div class="sk line w60" />
        <div class="sk line w40" />
      </div>
    </div>
    <div class="skeleton">
      <div class="sk thumb" />
      <div class="sk lines">
        <div class="sk line w40" />
        <div class="sk line w60" />
      </div>
    </div>
    <div class="skeleton">
      <div class="sk thumb" />
      <div class="sk lines">
        <div class="sk line w60" />
        <div class="sk line w40" />
      </div>
    </div>
  </div>

  <!-- 离线且没有缓存、本地队列也为空：用温和的离线横幅，而非红色错误条。
       本机生成与记录保存完全不受影响，不能让员工误以为"连不上服务器就不能用"。 -->
  <div v-else-if="hasError" class="result warn" role="status">
    <div class="head"><span class="ico">!</span>{{ errText.summary || '暂时连不上服务器' }}</div>
    <div>本机生成不受影响，记录会先保存在本机；网络恢复后点「重新加载」即可查看服务器上的全部历史。</div>
    <div v-if="errText.detail && errText.detail !== errText.summary" class="err-detail" :title="errText.detail">
      原始错误：{{ errText.detail }}
    </div>
    <button class="btn ghost sm mt-3" @click="emit('reload')">重新加载</button>
  </div>

  <div v-else-if="needsName" class="empty" role="status">
    <span class="e-ico">
      <svg viewBox="0 0 16 16" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round">
        <circle cx="8" cy="5.2" r="2.3" />
        <path d="M3.4 13.2c.5-2.3 2.3-3.5 4.6-3.5s4.1 1.2 4.6 3.5" />
      </svg>
    </span>
    <span class="e-main">先填写姓名，才能查询你的记录</span>
    <span class="e-sub">主管后台按姓名归集工作量。请到「设置 → 连接」填写并保存，再回到这里。</span>
    <button class="btn ghost sm" @click="emit('need-settings')">去设置</button>
  </div>

  <div v-else-if="isEmpty" class="empty" role="status">
    <span class="e-ico">
      <svg viewBox="0 0 16 16" width="20" height="20">
        <rect x="2.2" y="2.2" width="11.6" height="11.6" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.3" />
        <path d="M5 8.2l2 2 4-4.2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
    </span>
    <span class="e-main">{{ localOnly ? '本机还没有待上传的记录' : '此日期范围内暂无录用记录' }}</span>
    <span class="e-sub">
      <template v-if="localOnly">回到主窗口即可正常生成，记录会先保存在本机；连接服务器后自动上传。</template>
      <template v-else>回到主窗口，选期刊、填作者和标题，点「生成录用」。记录会自动出现在这里。
        <template v-if="custom || range !== 'all'">换个时间区间，或点「全部」看更早的记录。</template>
      </template>
    </span>
  </div>

  <div v-else-if="isFiltered" class="empty" role="status">
    <span class="e-ico">
      <AppIcon name="search" :size="20" :stroke="1.3" />
    </span>
    <span class="e-main">{{ hasMore ? '已加载的记录中暂无匹配' : '没有匹配的记录' }}</span>
    <span class="e-sub">{{ hasMore ? '还有更早的记录未加载。' : '换个关键词，或清掉上面的筛选条件试试。' }}</span>
    <button class="btn ghost sm" @click="emit('clear-filters')">清空筛选</button>
  </div>
</template>
