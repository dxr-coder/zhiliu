<script setup>
/**
 * 资产盘点 Tab：建任务（自动快照在册资产）→ 逐项 found 标记 → 确认出差异汇总
 * 数据流：javaApi GET/POST /asset-counts + /{id}/items + /{id}/items/record + /{id}/confirm
 * v1 确认只出差异清单不自动改资产状态（防误伤，丢失走报失流程）
 */
import { ref, onMounted } from 'vue'
import { javaApi } from '../../api/java'
import { toast } from '../../composables/useToast'

const counts = ref([])
const selected = ref(null)
const items = ref([])
const summary = ref(null)
const showCreate = ref(false)
const title = ref('')
const K_STATUS = { draft: '草稿', counting: '盘点中', confirmed: '已确认', cancelled: '已取消' }

const load = async () => {
  try {
    const r = await javaApi.get('/asset-counts')
    counts.value = r.data.data || []
  } catch { /* 静默 */ }
}

const openDetail = async (c) => {
  selected.value = c
  try {
    const [it, sm] = await Promise.allSettled([
      javaApi.get(`/asset-counts/${c.id}/items`),
      javaApi.get(`/asset-counts/${c.id}/summary`),
    ])
    items.value = it.status === 'fulfilled' ? (it.value.data.data || []) : []
    summary.value = sm.status === 'fulfilled' ? sm.value.data.data : null
  } catch { /* 静默 */ }
}

const create = async () => {
  if (!title.value) { toast.error('盘点标题必填'); return }
  try {
    await javaApi.post('/asset-counts', { title: title.value })
    toast.success('盘点任务已创建（在册资产已快照为明细）')
    showCreate.value = false
    title.value = ''
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '创建失败') }
}

const record = async (item, found) => {
  try {
    await javaApi.post(`/asset-counts/${selected.value.id}/items/record`, {
      assetId: item.assetId, found, locationNote: item.locationNote || '',
    })
    await openDetail(selected.value)
  } catch (e) { toast.error(e.response?.data?.msg || '录入失败') }
}

const confirm = async () => {
  try {
    const r = await javaApi.post(`/asset-counts/${selected.value.id}/confirm`)
    toast.success('盘点已确认')
    summary.value = r.data.data
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '确认失败') }
}

const AS_STATUS = { stock: '在库', assigned: '在用', repair: '维修中', lost: '丢失', disposed: '已报废' }

onMounted(load)
</script>

<template>
  <div>
    <div class="flex items-center justify-between mb-4">
      <p class="text-sm text-ink-3">资产盘点：建任务自动快照在册资产，逐项核对，确认出差异清单</p>
      <button class="px-4 py-2 rounded-lg bg-brand text-white text-sm" @click="showCreate = !showCreate">
        {{ showCreate ? '收起' : '+ 新建盘点' }}
      </button>
    </div>

    <div v-if="showCreate" class="p-4 rounded-2xl border border-line bg-surface mb-4 flex gap-2">
      <input v-model="title" placeholder="盘点标题（如 2026 Q4 IT 资产盘点）"
             class="flex-1 px-3 py-2 rounded-lg border border-line bg-transparent text-sm" />
      <button class="px-4 py-2 rounded-lg bg-brand text-white text-sm" @click="create">创建</button>
    </div>

    <div class="grid lg:grid-cols-2 gap-4">
      <!-- 任务列表 -->
      <div class="p-5 rounded-2xl border border-line bg-surface h-fit">
        <h3 class="font-medium mb-3">盘点任务</h3>
        <div v-if="!counts.length" class="text-sm text-ink-faint">暂无任务</div>
        <ul v-else class="space-y-2">
          <li v-for="c in counts" :key="c.id"
              class="p-3 rounded-xl border text-sm cursor-pointer transition"
              :class="selected && selected.id === c.id ? 'border-brand bg-brand-soft/30' : 'border-line hover:border-ink-3/40'"
              @click="openDetail(c)">
            <div class="flex items-center justify-between">
              <span class="font-medium">{{ c.title }}</span>
              <span class="px-1.5 py-0.5 rounded text-[11px] bg-gray-100">{{ K_STATUS[c.status] || c.status }}</span>
            </div>
            <div class="text-xs text-ink-3 mt-0.5 font-mono">{{ c.countNo }}</div>
          </li>
        </ul>
      </div>

      <!-- 明细 -->
      <div class="p-5 rounded-2xl border border-line bg-surface">
        <div v-if="!selected" class="text-sm text-ink-faint">选择左侧任务查看明细</div>
        <template v-else>
          <div class="flex items-center justify-between mb-3">
            <h3 class="font-medium">{{ selected.title }}</h3>
            <button v-if="selected.status !== 'confirmed'"
                    class="px-3 py-1.5 rounded-lg bg-brand text-white text-xs"
                    @click="confirm">确认盘点</button>
          </div>
          <!-- 差异汇总 -->
          <div v-if="summary" class="grid grid-cols-4 gap-2 mb-3 text-center">
            <div class="p-2 rounded-lg bg-body"><div class="text-lg font-semibold">{{ summary.total }}</div><div class="text-[11px] text-ink-3">总数</div></div>
            <div class="p-2 rounded-lg bg-body"><div class="text-lg font-semibold text-emerald-600">{{ summary.found }}</div><div class="text-[11px] text-ink-3">在位</div></div>
            <div class="p-2 rounded-lg bg-body"><div class="text-lg font-semibold text-red-600">{{ summary.missing }}</div><div class="text-[11px] text-ink-3">缺失</div></div>
            <div class="p-2 rounded-lg bg-body"><div class="text-lg font-semibold text-amber-600">{{ summary.unchecked }}</div><div class="text-[11px] text-ink-3">未盘</div></div>
          </div>
          <ul class="space-y-1.5 max-h-72 overflow-y-auto">
            <li v-for="it in items" :key="it.id" class="flex items-center gap-2 text-sm p-2 rounded-lg border border-line">
              <span class="font-mono text-xs text-ink-3 flex-1">资产#{{ it.assetId }}</span>
              <span v-if="it.countedAt" class="text-xs"
                    :class="it.found ? 'text-emerald-600' : 'text-red-600'">
                {{ it.found ? '在位' : '缺失' }}
              </span>
              <template v-if="!it.countedAt">
                <button class="px-2 py-1 rounded border border-line text-xs"
                        @click="record(it, true)">✓ 在位</button>
                <button class="px-2 py-1 rounded border border-line text-xs text-red-600"
                        @click="record(it, false)">缺失</button>
              </template>
            </li>
          </ul>
        </template>
      </div>
    </div>
  </div>
</template>
