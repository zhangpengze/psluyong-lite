<script setup lang="ts">
import { ref, watch } from 'vue'
import { api, type HistoryItem } from '../api/sidecar'

const props = defineProps<{ item: HistoryItem }>()
const failed = ref(false)
watch(() => props.item, () => { failed.value = false })
</script>

<template>
  <span v-if="failed" class="noimg" title="缩略图加载失败，可点击重试大图">无预览</span>
  <img v-else :src="api.imageUrl(item.id, false, item.created_at)" alt=""
    loading="lazy" decoding="async" @error="failed = true" />
</template>
