<script setup lang="ts">
import type { ClientConfig } from '../../api/sidecar'
const autoFold = defineModel<boolean>()

/** 设置 · 窗口分组：主题、主窗口置顶 / 自动贴边 / 关闭行为 */
defineProps<{
  form: ClientConfig
}>()
</script>

<template>
  <div class="field">
    <label for="window-theme">外观主题</label>
    <select id="window-theme" v-model="form.theme" aria-label="外观主题">
      <option value="system">跟随 Windows 系统</option>
      <option value="light">浅色模式</option>
      <option value="dark">深色模式</option>
    </select>
    <div class="hint">选择“跟随系统”后，Windows 切换深浅色时客户端会同步变化。</div>
  </div>
  <div class="field">
    <div class="setting-head">
      <span class="field-label" id="window-top-label">主窗口置顶</span>
      <label class="switch">
        <input v-model="form.always_on_top" type="checkbox" aria-labelledby="window-top-label" />
        <span class="sw" />
        <span class="switch-state">{{ form.always_on_top ? '开' : '关' }}</span>
      </label>
    </div>
    <div class="hint">打开记录或设置时，主窗口会暂时取消置顶。</div>
  </div>
  <div class="field">
    <div class="setting-head">
      <span class="field-label" id="window-fold-label">同步成功后自动收纳</span>
      <label class="switch">
        <input v-model="autoFold" type="checkbox" aria-labelledby="window-fold-label" />
        <span class="sw" />
        <span class="switch-state">{{ autoFold ? '开' : '关' }}</span>
      </label>
    </div>
    <div class="hint">生成并同步成功且无警告时，空闲 3 秒后收为悬浮条。</div>
  </div>
  <div class="field">
    <div class="setting-head">
      <span class="field-label" id="window-dock-label">拖到边缘自动贴边</span>
      <label class="switch">
        <input v-model="form.auto_dock" type="checkbox" aria-labelledby="window-dock-label" />
        <span class="sw" />
        <span class="switch-state">{{ form.auto_dock ? '开' : '关' }}</span>
      </label>
    </div>
    <div class="hint">距屏幕左、右或上边缘 24 像素内松手时，吸附到最近的一侧。</div>
  </div>
  <div class="field">
    <div class="setting-head">
      <span class="field-label" id="window-close-label">关闭主窗口时</span>
      <label class="switch">
        <input v-model="form.close_to_tray" type="checkbox" aria-labelledby="window-close-label" />
        <span class="sw" />
        <span class="switch-state">{{ form.close_to_tray ? '隐藏到托盘' : '关闭主窗口' }}</span>
      </label>
    </div>
    <div class="hint">{{ form.close_to_tray ? '隐藏后可从托盘菜单重新打开或退出。' : '关闭主窗口即退出程序；等待生成结束时会先确认。' }}</div>
  </div>
  <div class="settings-preview window-preview"><strong>窗口行为预览</strong><div class="preview-mini"><span>期刊录用助手</span><b>{{ autoFold ? '同步成功后收纳为悬浮条' : '保持主窗口打开' }}</b></div><small>当前设置只影响本机窗口，不会改变网站或服务器数据。</small></div>
</template>
