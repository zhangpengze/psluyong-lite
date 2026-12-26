import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'

const mocks = vi.hoisted(() => ({
  closeWhileDirty: null as null | ((exitAfterClose: boolean) => Promise<void>),
  setSettingsDirty: vi.fn(async (_dirty: boolean) => {}),
  closeCurrentWindow: vi.fn(async () => {}),
  forceQuit: vi.fn(async () => {}),
}))

vi.mock('../api/windowCtl', () => ({
  hasTauri: () => true,
  listenCloseWhileSettingsDirty: (cb: (exitAfterClose: boolean) => Promise<void>) => {
    mocks.closeWhileDirty = cb
  },
  setSettingsDirty: (dirty: boolean) => mocks.setSettingsDirty(dirty),
  closeCurrentWindow: () => mocks.closeCurrentWindow(),
  forceQuit: () => mocks.forceQuit(),
  showSuccessNotice: vi.fn(async () => {}),
}))

import SettingsPanel from './SettingsPanel.vue'
import { api, type ClientConfig } from '../api/sidecar'
import { useConfirm } from '../composables/useConfirm'
import { useToast } from '../composables/useToast'

const CONFIG = {
  server_url: 'http://192.168.1.10:8080',
  api_key: 'secret',
  employee_name: '张三',
  ps_path: '',
  output_dir: 'D:/成品',
  backup_enabled: false,
  backup_dir: '',
  template_dir: '',
  jpg_quality: 10,
  auto_clear: true,
  last_template_id: '',
  last_partner: '',
  partners: [],
  author_placeholder: '{{作者}}',
  title_placeholder: '{{标题}}',
  filename_rule: 'author_title',
  always_on_top: false,
  dock_side: '',
  auto_dock: true,
  close_to_tray: true,
  win_x: -1,
  win_y: -1,
  history_win_x: -1,
  history_win_y: -1,
  settings_win_x: -1,
  settings_win_y: -1,
  theme: 'dark',
} as ClientConfig

describe('设置窗未保存改动关闭流程', () => {
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    mocks.closeWhileDirty = null
    mocks.setSettingsDirty.mockReset().mockResolvedValue(undefined)
    mocks.closeCurrentWindow.mockReset().mockResolvedValue(undefined)
    mocks.forceQuit.mockReset().mockResolvedValue(undefined)
    useToast().toasts.value.length = 0
    useConfirm().resolveConfirm(false)
    vi.spyOn(api, 'status').mockRejectedValue(new Error('offline'))
  })

  afterEach(() => {
    useConfirm().resolveConfirm(false)
    wrapper?.unmount()
    wrapper = undefined
    vi.restoreAllMocks()
  })

  async function mountDirty() {
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG }, serverOk: true, templates: [], ps: null },
    })
    await wrapper.get('#settings-tab-account').trigger('click')
    await wrapper.get('input[aria-label="员工姓名"]').setValue('李四')
    await nextTick()
    await vi.waitFor(() => expect(mocks.setSettingsDirty).toHaveBeenLastCalledWith(true))
    expect(mocks.closeWhileDirty).toBeTypeOf('function')
  }

  async function confirmDirtyClose(exitAfterClose: boolean) {
    const closing = mocks.closeWhileDirty!(exitAfterClose)
    useConfirm().resolveConfirm(true)
    await closing
  }

  it('主窗或托盘正在退出时，确认丢弃设置改动后继续完成退出', async () => {
    await mountDirty()

    await confirmDirtyClose(true)

    expect(mocks.setSettingsDirty).toHaveBeenLastCalledWith(false)
    expect(mocks.forceQuit).toHaveBeenCalledTimes(1)
    expect(mocks.closeCurrentWindow).not.toHaveBeenCalled()
  })

  it('普通关闭设置窗只关闭当前窗口，不退出整个程序', async () => {
    await mountDirty()

    await confirmDirtyClose(false)

    expect(mocks.closeCurrentWindow).toHaveBeenCalledTimes(1)
    expect(mocks.forceQuit).not.toHaveBeenCalled()
  })

  it('保存已完成但 Rust 仍按旧脏状态拦截时直接放行，不误弹未保存提示', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG }, serverOk: true, templates: [], ps: null },
    })
    await vi.waitFor(() => expect(mocks.closeWhileDirty).toBeTypeOf('function'))
    expect(useConfirm().confirmState.value).toBeNull()

    await mocks.closeWhileDirty!(false)

    expect(useConfirm().confirmState.value).toBeNull()
    expect(mocks.setSettingsDirty).toHaveBeenLastCalledWith(false)
    expect(mocks.closeCurrentWindow).toHaveBeenCalledTimes(1)
  })

  it('关闭窗口失败时恢复脏标志，避免下一次无提示丢失编辑', async () => {
    await mountDirty()
    mocks.closeCurrentWindow.mockRejectedValueOnce(new Error('denied'))

    await confirmDirtyClose(false)

    expect(mocks.setSettingsDirty).toHaveBeenLastCalledWith(true)
    expect(useToast().toasts.value.slice(-1)[0]?.text).toContain('无法关闭设置窗')
  })

  it('放行未保存状态失败时不会继续关闭，也不会留下未处理异常', async () => {
    await mountDirty()
    mocks.setSettingsDirty.mockRejectedValueOnce(new Error('denied'))

    await confirmDirtyClose(false)

    expect(mocks.closeCurrentWindow).not.toHaveBeenCalled()
    expect(useToast().toasts.value.slice(-1)[0]?.text).toContain('无法同步未保存状态')
    expect(useToast().toasts.value.slice(-1)[0]?.type).not.toBe('error')

    mocks.setSettingsDirty.mockResolvedValue(undefined)
    await confirmDirtyClose(false)
    expect(mocks.closeCurrentWindow).toHaveBeenCalledTimes(1)
  })
})
