<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { shouldCloseStatusDetail } from '../utils/statusDetail'
import { api } from '../api/sidecar'
import { useConfirm } from '../composables/useConfirm'
import { useToast } from '../composables/useToast'

const props = defineProps<{
  name: string
  origins: { source: string; count: number }[]
  target: string
  serverOk: boolean
  pending: number
  syncing: boolean
  pendingBlocked: number
  deadCount: number
  unsynced: number
  unsyncedHint: string
  blockedHint: string
  blockedDetail: string
  /** 未配置服务器（本机模式）：离线措辞改为引导连接，而非"服务器离线"故障 */
  serverConfigured?: boolean
}>()
const emit = defineEmits<{ flush: []; retry: []; settings: []; refresh: [] }>()
const { confirm } = useConfirm()
const { toast } = useToast()
const moving = ref(false)
async function transfer(source: string, count: number) {
  const { name, target } = props
  if (moving.value || props.syncing) return
  moving.value = true
  let attempted = false
  try {
    if (!await confirm({ title: '确认转移本机记录', danger: true,
      message: `将 ${name} 的 ${count} 条记录从 ${source || '未标记来源'} 转至 ${target}。待上传记录会自动补传，请确认属于同一业务。`,
      confirmText: '确认转移' }) || props.syncing) return
    attempted = true
    const response = await api.reassignQueue(source, count, name, target)
    if (!response.ok) throw new Error(response.error || '')
    // 部分转移必须如实说：磁盘出错时后端只搬了一部分就返回，
    // 报成"已转移 N 条"会让员工以为这批已经处理完，剩下的再也没人管。
    if (response.moved < count) {
      toast(`已转移 ${response.moved} 条，还有 ${count - response.moved} 条未转移，请刷新后重试`, 'warning')
    } else {
      toast(`已转移 ${response.moved} 条，需处理的记录请手动重试`, 'success')
    }
  } catch {
    toast('转移未完成，请刷新核对积压后重试', 'error')
  } finally {
    moving.value = false
    if (attempted) emit('refresh')
  }
}
const statusDetailOpen = ref(false)
// 异常全部消失后底栏会隐藏；把展开状态收好，避免下次再出现异常时自动弹开旧详情
// 「待上传」也算异常：底栏在 pending>0 时仍然显示，详情不该被提前收掉。
// 只有底栏真正会隐藏（无 origins 且服务器在线）时才复位展开状态。
watch([() => props.pending, () => props.unsynced, () => props.deadCount,
  () => props.origins.length, () => props.serverOk], ([pending, unsyncedCount, dead]) => {
  if (!props.origins.length && props.serverOk && shouldCloseStatusDetail(pending, unsyncedCount, dead)) {
    statusDetailOpen.value = false
  }
})
const page = ref(1)
const detail = ref<Awaited<ReturnType<typeof api.queueDetails>>>()
const failed = ref(false)
watch([statusDetailOpen, () => props.name, () => props.pending, () => props.deadCount], () => { page.value = 1 })
watch([statusDetailOpen, page, () => props.name, () => props.pending, () => props.deadCount, () => props.syncing], async (_, __, cleanup) => {
  let active = true
  cleanup(() => { active = false })
  detail.value = undefined
  failed.value = false
  if (!statusDetailOpen.value || !(props.pending || props.deadCount)) return
  try {
    const res = await api.queueDetails(page.value)
    if (!res.ok) throw new Error()
    if (active) detail.value = res
  } catch {
    if (active) failed.value = true
  }
})
const deadHint = computed(
  () =>
    '请核对下方原因，恢复缺失的图片或修正配置后重新上传。仍失败请联系主管。',
)
</script>

<template>
  <footer
    v-if="(pending > 0 || deadCount > 0 || unsynced > 0 || origins.length || !serverOk)"
    class="statusbar"
  >
    <span v-if="origins.length" class="dead status-summary">待确认目标服务器</span>
    <span v-if="!serverOk" class="status-summary">{{ serverConfigured === false ? '本机模式 · 记录保存在本机' : '服务器离线' }}</span>
    <span v-if="pending > 0" class="status-summary">待上传 {{ pending }} 条</span>
    <span v-if="unsynced > 0" class="dead status-summary">记录待保存 {{ unsynced }} 条</span>
    <span v-if="deadCount > 0" class="dead status-summary">需处理 {{ deadCount }} 条</span>
    <!-- 受阻原因较长，默认不挤在底栏；点「详情」展开完整说明与处理入口 -->
    <button
      v-if="pending > 0 || unsynced > 0 || deadCount > 0 || origins.length"
      type="button"
      class="status-detail-btn"
      :aria-expanded="statusDetailOpen"
      @click="statusDetailOpen = !statusDetailOpen"
    >{{ statusDetailOpen ? '收起' : '详情' }}</button>
    <div class="spacer" />
    <button v-if="serverConfigured === false" type="button" class="link status-action" @click="emit('settings')">连接服务器</button>
    <span v-if="syncing" role="status" class="status-summary">正在补传…</span>
    <template v-else>
      <button v-if="pending > 0 && serverConfigured !== false" type="button" class="link status-action" @click="emit('flush')">立即补传</button>
      <button v-if="deadCount > 0" type="button" class="dead-link status-action" @click="emit('retry')">重新上传</button>
    </template>
    <div v-if="statusDetailOpen" class="status-detail">
      <div v-for="origin in origins" :key="origin.source" class="sd-item dead">
        <b>{{ origin.source || '旧版本遗留（未标记服务器）' }} · {{ origin.count }} 条未转移</b>
        <button class="link" :disabled="moving || syncing" @click="transfer(origin.source, origin.count)">核对并转移</button>
      </div>
      <div v-if="pendingBlocked > 0" class="sd-item blocked">
        <b>{{ pendingBlocked }} 条因配置问题无法补传</b>
        <!-- 原文（如 HTTP 401: Unauthorized）不进正文，只挂 title：
             正文要告诉员工该去改什么，原文是给报障用的 -->
        <span :title="blockedDetail">{{ blockedHint }}</span>
        <button type="button" class="link" @click="emit('settings')">检查连接设置</button>
      </div>
      <div v-if="unsynced > 0" class="sd-item dead">
        <b>{{ unsynced }} 条记录待保存</b>
        <span>{{ unsyncedHint }}</span>
      </div>
      <div v-if="deadCount > 0" class="sd-item dead">
        <b>{{ deadCount }} 条已在本地留档</b>
        <span>{{ deadHint }}</span>
      </div>
      <span v-if="failed">明细加载失败，请收起后重试</span>
      <span v-else-if="!detail && (pending || deadCount)">正在加载明细…</span>
      <div v-for="(row, index) in detail?.items" :key="index" class="sd-item queue-line">
        <b>{{ row.dead ? '需处理' : '待上传' }} · {{ row.date }} {{ row.author }}</b>
        <span>{{ row.title }}</span>
        <span v-if="row.reason">{{ row.reason }}</span>
      </div>
      <div v-if="detail && detail.pages > 1" class="row center">
        <button class="link" :disabled="page === 1" @click="page--">上一页</button>
        {{ page }} / {{ detail.pages }}
        <button class="link" :disabled="page >= detail.pages" @click="page++">下一页</button>
      </div>
    </div>
  </footer>
</template>
