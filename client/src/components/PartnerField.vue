<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { api } from '../api/sidecar'
import { useToast } from '../composables/useToast'

const props = defineProps<{ partners: string[]; inherited: boolean; disabled: boolean }>()
const partner = defineModel<string>({ required: true })
const emit = defineEmits<{ saved: [string[]] }>()
const { toast } = useToast()
const editing = ref(false)
const draft = ref('')
const saving = ref(false)
const input = ref<HTMLInputElement>()
const select = ref<HTMLSelectElement>()
const temporary = computed(() => partner.value && !props.partners.includes(partner.value))

function choose(event: Event) {
  if (saving.value) return
  const field = event.target as HTMLSelectElement
  if (!field.selectedOptions[0]?.hasAttribute('data-manual')) {
    partner.value = field.value
    return
  }
  draft.value = temporary.value ? partner.value : ''
  editing.value = true
  nextTick(() => input.value?.select())
}

async function finish(save: boolean, keyboard = false) {
  if (!editing.value || saving.value) return
  const name = draft.value.trim()
  if (save && name.length > 100) {
    toast('合作代理最多 100 字，请缩短名称', 'warning')
    input.value?.focus()
    return
  }
  editing.value = false
  const focusSelect = () => {
    if (keyboard) nextTick(() => select.value?.focus())
  }
  if (!save || !name) {
    focusSelect()
    return
  }
  partner.value = name
  if (props.partners.includes(name)) {
    focusSelect()
    return
  }
  saving.value = true
  try {
    const res = await api.addPartner(name)
    if (!res.ok) throw new Error(res.error)
    emit('saved', res.partners)
  } catch (e) {
    toast('名称已填入，未加入预设。' + (e instanceof Error ? e.message : '请稍后重试'), 'warning')
  } finally {
    saving.value = false
    focusSelect()
  }
}

function onKey(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229 || !['Enter', 'Escape'].includes(event.key)) return
  event.preventDefault()
  event.stopPropagation()
  void finish(event.key === 'Enter', true)
}
</script>

<template>
  <div class="partner-field">
    <input v-if="editing" ref="input" v-model="draft" type="text" class="ctl" autocomplete="off"
      placeholder="输入新名称" aria-label="手动填写合作代理" title="回车或离开输入框自动加入预设，Esc 取消"
      :disabled="disabled || saving" :aria-busy="saving" @keydown="onKey" @blur="finish(true)" />
    <select v-else ref="select" class="ctl" :value="partner" :disabled="disabled || saving"
      :aria-busy="saving" aria-label="合作代理（选填）" :title="partner || '合作代理（选填）'" @change="choose">
      <option value="">合作代理（选填）</option>
      <option v-if="temporary" :value="partner">{{ partner }}</option>
      <option v-for="name in partners" :key="name" :value="name">{{ name }}</option>
      <option data-manual :value="'\n'">＋ 手动填写…</option>
    </select>
    <span v-if="saving" role="status">正在加入…</span>
    <span v-else-if="inherited && !editing" title="沿用上次生成的合作代理，生成前请核对">沿用</span>
  </div>
</template>
