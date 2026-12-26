import { afterEach, vi } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'

const mocks = vi.hoisted(() => ({
  exportImage: vi.fn(),
  exportStatus: vi.fn(),
  saveConfig: vi.fn(),
  cancelExport: vi.fn(),
  toast: vi.fn(),
  confirm: vi.fn(async () => true),
}))

vi.mock('../api/sidecar', () => ({
  api: {
    exportImage: (p: unknown) => mocks.exportImage(p),
    exportStatus: (id: string) => mocks.exportStatus(id),
    saveConfig: (p: unknown) => mocks.saveConfig(p),
    cancelExport: (id: string) => mocks.cancelExport(id),
  },
}))

vi.mock('./useToast', () => ({ useToast: () => ({ toast: mocks.toast }) }))
vi.mock('./useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))

import { useExportTask } from './useExportTask'
import type { ClientConfig } from '../api/sidecar'

export { mocks }
const wrappers: VueWrapper[] = []

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
})

export function okResult(over: Record<string, unknown> = {}) {
  return {
    ok: true,
    finished: true,
    task_id: 'task-1',
    image_path: 'C:/期刊投稿/李四.jpg',
    image_name: '李四.jpg',
    warnings: [],
    duration_ms: 8000,
    uploaded: true,
    queued: false,
    upload_message: '',
    record_id: 1,
    ...over,
  }
}

export function makeOpts(over: Record<string, unknown> = {}) {
  const author = ref('李四')
  const title = ref('基于深度学习的图像分割方法研究')
  const opts = {
    templateId: ref('tpl-1'),
    templates: () => [{ id: 'tpl-1', name: '期刊', filename: '期刊.psd', size: 1, journal: '期刊' }],
    author,
    title,
    partner: ref('华东出版社'),
    config: () => ({ auto_clear: true }) as unknown as ClientConfig,
    canStart: () => true,
    onExported: vi.fn(),
    scrollResult: vi.fn(async () => {}),
    focusAuthor: vi.fn(),
    ...over,
  }
  return { opts, author, title }
}

/**
 * 在真组件里调用 composable。
 *
 * 直接调会报警「onUnmounted 没有活动组件」，那个警告背后是更实际的问题：
 * 组件的卸载清理（stopTimers）根本没被注册。挂一个空组件既消掉警告，
 * 也顺带证明这个 composable 在组件里能正常用。
 */
export function mountTask(opts: Record<string, unknown>) {
  let task: ReturnType<typeof useExportTask> | undefined
  const Host = defineComponent({
    setup() {
      task = useExportTask(opts as never)
      return () => h('div')
    },
  })
  wrappers.push(mount(Host))
  if (!task) throw new Error('composable 没有被调用')
  return task
}
