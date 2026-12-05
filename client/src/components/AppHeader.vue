<script setup lang="ts">
/**
 * 主窗头部：logo + 记录/设置入口 + 窗口控件 + 服务器状态（单行）。
 * 窗口控件（置顶/贴边）只在 Tauri 里出现；浏览器预览由 hasWindowCtl=false 隐藏。
 */
defineProps<{
  serverOk: boolean
  pinned: boolean
  docked: boolean
  theme: 'dark' | 'light'
  hasWindowCtl: boolean
}>()
const emit = defineEmits<{
  'open-aux': [kind: 'history' | 'settings']
  'toggle-pin': []
  'toggle-dock': []
  'toggle-theme': []
}>()
</script>

<template>
  <header class="header">
    <!-- 只留「录」图标：软件名已由系统标题栏显示，再写一遍就是两行重复，
         而且在 360px 里白占约 70px 给图标按钮 -->
    <div class="h-logo" title="期刊录用助手">录</div>

    <div class="h-actions">
      <button class="icon-btn" title="记录（独立窗口）" aria-label="打开记录窗口" @click="emit('open-aux', 'history')">
        <svg viewBox="0 0 16 16" width="13" height="13">
          <circle cx="8" cy="8" r="5.8" fill="none" stroke="currentColor" stroke-width="1.3" />
          <path d="M8 4.8V8l2.3 1.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
        </svg>
      </button>
      <button class="icon-btn" title="设置（独立窗口）" aria-label="打开设置窗口" @click="emit('open-aux', 'settings')">
        <svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="8" cy="8" r="2.2" />
          <path d="M6.7 1.8h2.6l.4 1.7 1.5.6 1.5-.9 1.8 1.8-.9 1.5.6 1.5 1.7.4v2.6l-1.7.4-.6 1.5.9 1.5-1.8 1.8-1.5-.9-1.5.6-.4 1.7H6.7l-.4-1.7-1.5-.6-1.5.9-1.8-1.8.9-1.5-.6-1.5-1.7-.4V8l1.7-.4.6-1.5-.9-1.5 1.8-1.8 1.5.9 1.5-.6z" />
        </svg>
      </button>
      <template v-if="hasWindowCtl">
        <button class="icon-btn" :class="{ active: pinned }" :title="pinned ? '取消置顶' : '置顶窗口'" :aria-label="pinned ? '取消置顶' : '置顶窗口'" :aria-pressed="pinned" @click="emit('toggle-pin')">
          <svg viewBox="0 0 16 16" width="13" height="13">
            <path d="M9.5 1.8l4.7 4.7-2.1.6-1.2 3.2-2.2-2.2-3.4 3.4 3.4-3.4-2.2-2.2 3.2-1.2z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" />
          </svg>
        </button>
        <button class="icon-btn" :class="{ active: docked }" :title="docked ? '取消贴边隐藏' : '贴边隐藏'" :aria-label="docked ? '取消贴边隐藏' : '贴边隐藏'" :aria-pressed="docked" @click="emit('toggle-dock')">
          <svg viewBox="0 0 16 16" width="13" height="13">
            <rect x="2.2" y="2.6" width="11.6" height="10.8" rx="2" fill="none" stroke="currentColor" stroke-width="1.3" />
            <path d="M2.2 5.4h3.2v5.2H2.2" fill="none" stroke="currentColor" stroke-width="1.3" />
          </svg>
        </button>
      </template>
      <!-- 主题一键切换：设置里那份已撤，同一个开关不该有两个入口。
           设置用齿轮，主题用太阳/月亮，两个入口不再混淆；
           title 和 accessible name 都说明点下去会变成什么。 -->
      <button
        class="icon-btn"
        :title="theme === 'light' ? '切换到深色主题' : '切换到浅色主题'"
        :aria-label="theme === 'light' ? '切换到深色主题' : '切换到浅色主题'"
        @click="emit('toggle-theme')"
      >
        <!-- 齿轮只用于设置入口；这里用太阳/月亮明确表达主题切换 -->
        <svg v-if="theme === 'light'" viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round">
          <circle cx="8" cy="8" r="2.7" />
          <path d="M8 1.4v1.3M8 13.3v1.3M1.4 8h1.3M13.3 8h1.3M3.3 3.3l.9.9M11.8 11.8l.9.9M12.7 3.3l-.9.9M4.2 11.8l-.9.9" />
        </svg>
        <svg v-else viewBox="0 0 16 16" width="13" height="13">
          <path d="M13.1 9.6A5.5 5.5 0 0 1 6.4 2.9a5.6 5.6 0 1 0 6.7 6.7z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" />
        </svg>
      </button>
      <span
        class="dot"
        :class="serverOk ? 'on' : 'off'"
        role="status"
        :aria-label="serverOk ? '服务器正常' : '服务器离线，记录会存在本地'"
        :title="serverOk ? '服务器正常' : '服务器离线，记录会存在本地'"
      >
        {{ serverOk ? '' : '离线' }}
      </span>
    </div>
  </header>
</template>
