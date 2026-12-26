<script setup lang="ts">
const partners = defineModel<string>({ required: true })
</script>
<template>
  <div class="field">
    <label for="settings-partners">合作代理名单（一行一个）</label>
    <textarea id="settings-partners" v-model="partners" rows="8" placeholder="清禾文化&#10;华东出版社" />
    <div class="hint">常用名称会出现在主窗口下拉框。空行会自动忽略，重复名称会自动合并。</div>
  </div>
</template>
