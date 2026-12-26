import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import { useSetupChecklist } from './useSetupChecklist'
import type { ClientConfig } from '../api/sidecar'

function cfg(over: Partial<ClientConfig> = {}): ClientConfig {
  return {
    server_url: '',
    api_key: '',
    employee_name: '',
    ps_path: '',
    output_dir: '',
    backup_enabled: false,
    backup_dir: '',
    jpg_quality: 10,
    auto_clear: true,
    last_template_id: '',
    last_partner: '',
    partners: [],
    template_dir: '',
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
    ...over,
  }
}

describe('useSetupChecklist', () => {
  it('只把姓名算进生成闸门：没填姓名时拦住并点名姓名', () => {
    const { ready, missingItems } = useSetupChecklist(ref(cfg({ employee_name: '  ' })))
    expect(ready.value).toBe(false)
    expect(missingItems.value.map((i) => i.short)).toEqual(['姓名'])
  })

  it('填了姓名即使没配服务器地址与密钥也 ready，不拦生成', () => {
    const { ready, missingItems } = useSetupChecklist(ref(cfg({ employee_name: '张三' })))
    expect(ready.value).toBe(true)
    expect(missingItems.value).toEqual([])
  })

  it('配置尚未到达（null）时按未就绪处理', () => {
    const { ready, missingItems } = useSetupChecklist(ref(null))
    expect(ready.value).toBe(false)
    expect(missingItems.value.map((i) => i.short)).toEqual(['姓名'])
  })
})
