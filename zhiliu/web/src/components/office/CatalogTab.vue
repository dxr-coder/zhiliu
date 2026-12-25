<script setup>
/**
 * 服务目录 Tab：标准化服务请求入口（点击跳对应表单页签）
 * 数据流：javaApi GET /service-catalog → 卡片网格 → emit('go', target)
 */
import { ref, onMounted } from 'vue'
import { javaApi } from '../../api/java'

const emit = defineEmits(['go'])
const items = ref([])

const ICON = { it: '🛠', hr: '🌴', finance: '💰', admin: '🏢' }

onMounted(async () => {
  try {
    const r = await javaApi.get('/service-catalog')
    items.value = r.data.data || []
  } catch { /* 静默：目录空不挡页面 */ }
})
</script>

<template>
  <div>
    <p class="text-sm text-ink-3 mb-3">选择要办理的服务，直达对应表单</p>
    <div v-if="!items.length" class="text-sm text-ink-faint">目录加载中或为空</div>
    <div class="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
      <button v-for="it in items" :key="it.id"
              class="text-left p-4 rounded-2xl border border-line bg-surface hover:border-ink-3/50 hover:shadow-[var(--shadow-card)] transition group"
              @click="emit('go', it.target)">
        <div class="text-xl mb-2">{{ ICON[it.category] || '📋' }}</div>
        <div class="text-sm font-medium text-ink group-hover:text-brand transition">{{ it.name }}</div>
        <div class="text-xs text-ink-3 mt-1 line-clamp-2">{{ it.description }}</div>
        <div class="text-[11px] text-brand mt-2">去办理 →</div>
      </button>
    </div>
  </div>
</template>
