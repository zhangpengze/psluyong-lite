<script setup lang="ts">
import { computed } from 'vue'
import { splitErrorText } from '../utils/errorText'

const props = defineProps<{
  loadError: string
  configured: boolean
  comAvailable: boolean
  comError: string
  psMissing: boolean
  route: string
  templateError: string
  templateWarning: string
}>()
const emit = defineEmits<{ retry: []; settings: []; reload: [] }>()
const bootErr = computed(() => splitErrorText(props.loadError))
</script>

<template>
  <div v-if="loadError" class="result fail" role="alert">
    <div class="head"><span class="ico">!</span>{{ bootErr.summary }}</div>
    <div>正在连接的是本机内置服务（与主管服务器无关，无需联网）。它由客户端自动重启（通常几秒），点下面按钮再试一次；多次失败请把「设置 → 高级」里的日志发给管理员。</div>
    <div
      v-if="bootErr.detail && bootErr.detail !== bootErr.summary"
      class="err-detail"
      :title="bootErr.detail"
    >原始错误：{{ bootErr.detail }}</div>
    <button class="btn ghost sm mt-3" @click="emit('retry')">重试启动本机服务</button>
  </div>

  <div v-if="configured && !comAvailable && route === 'main'" class="result warn">
    <div class="head"><span class="ico">!</span>暂时无法生成</div>
    <div>{{ comError || 'Photoshop 自动化组件不可用，请联系主管检查客户端安装。' }}</div>
  </div>

  <div v-else-if="psMissing && route === 'main'" class="result warn">
    <div class="head"><span class="ico">!</span>未识别到本机安装的 Photoshop</div>
    <div>
      自动识别没找到 Photoshop（任意版本、任意盘符都会找）。请先安装，
      或到设置里手动指定路径。
    </div>
    <button class="btn ghost sm mt-3" @click="emit('settings')">去设置</button>
  </div>

  <div v-if="templateError && route === 'main'" class="result warn" role="alert">
    期刊列表更新失败：{{ templateError }}
    <button class="link" @click="emit('reload')">重新加载期刊</button>
  </div>
  <div v-else-if="templateWarning && route === 'main'" class="result warn" role="status">
    {{ templateWarning }}
    <button class="link" @click="emit('reload')">重新检查模板目录</button>
  </div>
</template>
