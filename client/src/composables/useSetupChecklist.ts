import { computed, type Ref } from 'vue'
import type { ClientConfig } from '../api/sidecar'

/**
 * 生成前的最小配置清单：只要求姓名。
 *
 * 服务器地址/密钥不在这里拦：生成完全在本机完成，没配服务器时记录
 * 自动进离线队列（见 sidecar reporter），配置好后再自动补传。
 * 服务器连接状态由底栏和设置页表达，不作为"能不能出图"的闸门。
 */
export function useSetupChecklist(cfg: Ref<ClientConfig | null>) {
  const setupItems = computed(() => [
    { label: '填写员工姓名', short: '姓名', done: !!cfg.value?.employee_name?.trim() },
  ])
  /** 只列还没做的项，已完成的不占地方；短词印在主按钮上，完整说法挂按钮 title */
  const missingItems = computed(() => setupItems.value.filter((i) => !i.done))
  const ready = computed(() => setupItems.value.every((i) => i.done))

  return { missingItems, ready }
}
