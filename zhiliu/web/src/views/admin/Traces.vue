<script setup>
/**
 * Trace 监控页：最近请求链路列表 + 单条详情
 * 数据流：api GET /stats/traces?limit=50 → 表格；点击行 → GET /stats/trace/{id} → 抽屉详情
 * 口径：admin 限定（后端 require_role('admin')）；trace_id 与日志/审计互查
 */
import { ref, onMounted } from 'vue'
import api from '../../api'
import { toast } from '../../composables/useToast'

const items = ref([])
const detail = ref(null)
const loading = ref(false)

const load = async () => {
  loading.value = true
  try {
    const r = await api.get('/stats/traces', { params: { limit: 50 } })
    items.value = r.data.items || []
  } catch (e) {
    toast.error(e.response?.data?.detail || '加载失败')
  } finally {
    loading.value = false
  }
}

const openDetail = async (row) => {
  try {
    const r = await api.get('/stats/trace/' + row.trace_id)
    detail.value = r.data || row
  } catch (e) {
    toast.error('详情加载失败')
  }
}

const statusClass = (s) => s >= 500 ? 'text-red-600' : s >= 400 ? 'text-amber-600' : 'text-emerald-600'

onMounted(load)
</script>

<template>
  <div>
    <div class="flex items-center justify-between mb-4">
      <div>
        <h1 class="text-xl font-semibold text-ink">链路监控</h1>
        <p class="text-xs text-ink-3 mt-1">最近 50 条请求 · trace_id 可与日志/审计互查</p>
      </div>
      <button class="px-3 py-1.5 rounded-lg border border-line text-sm hover:border-ink-3/50" @click="load">刷新</button>
    </div>

    <div class="grid lg:grid-cols-5 gap-4">
      <!-- 列表 -->
      <div class="lg:col-span-3 rounded-card bg-surface border border-line overflow-hidden">
        <div v-if="loading" class="p-6 text-sm text-ink-faint">加载中…</div>
        <div v-else-if="!items.length" class="p-6 text-sm text-ink-faint">暂无链路数据</div>
        <table v-else class="w-full text-sm">
          <thead class="bg-body text-xs text-ink-3">
            <tr>
              <th class="text-left px-3 py-2 font-medium">时间</th>
              <th class="text-left px-3 py-2 font-medium">方法/路径</th>
              <th class="px-3 py-2 font-medium">状态</th>
              <th class="px-3 py-2 font-medium">耗时</th>
              <th class="text-left px-3 py-2 font-medium">Agent</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="t in items" :key="t.trace_id"
                class="border-t border-line hover:bg-body cursor-pointer transition"
                @click="openDetail(t)">
              <td class="px-3 py-2 text-xs text-ink-3 tabular-nums">{{ String(t.created_at || '').slice(5, 19) }}</td>
              <td class="px-3 py-2">
                <span class="text-xs font-mono text-ink-2">{{ t.method }}</span>
                <span class="text-xs ml-1">{{ t.path }}</span>
              </td>
              <td class="px-3 py-2 text-center text-xs font-medium" :class="statusClass(t.status_code)">{{ t.status_code }}</td>
              <td class="px-3 py-2 text-xs text-center tabular-nums">{{ t.total_time }}s</td>
              <td class="px-3 py-2 text-xs text-ink-3">{{ t.agent_name || '-' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 详情 -->
      <div class="lg:col-span-2 rounded-card bg-surface border border-line p-5 h-fit">
        <h2 class="text-sm font-medium text-ink mb-3">链路详情</h2>
        <div v-if="!detail" class="text-sm text-ink-faint">点击左侧查看单条链路</div>
        <template v-else>
          <dl class="space-y-2 text-sm">
            <div class="flex justify-between"><dt class="text-ink-3">trace_id</dt>
              <dd class="font-mono text-xs">{{ detail.trace_id }}</dd></div>
            <div class="flex justify-between"><dt class="text-ink-3">状态</dt>
              <dd :class="statusClass(detail.status_code)">{{ detail.status_code }}</dd></div>
            <div class="flex justify-between"><dt class="text-ink-3">耗时</dt>
              <dd class="tabular-nums">{{ detail.total_time }}s</dd></div>
            <div class="flex justify-between"><dt class="text-ink-3">用户</dt>
              <dd>{{ detail.user_id || '-' }}</dd></div>
            <div class="flex justify-between"><dt class="text-ink-3">Agent</dt>
              <dd>{{ detail.agent_name || '-' }}</dd></div>
            <div class="flex justify-between"><dt class="text-ink-3">意图/情感</dt>
              <dd>{{ detail.intent || '-' }} / {{ detail.sentiment || '-' }}</dd></div>
            <div class="flex justify-between"><dt class="text-ink-3">Token 入/出</dt>
              <dd>{{ detail.input_tokens || 0 }} / {{ detail.output_tokens || 0 }}</dd></div>
            <div v-if="detail.error_msg" class="p-2 rounded-lg bg-red-500/10 text-red-600 text-xs">
              {{ detail.error_msg }}
            </div>
          </dl>
        </template>
      </div>
    </div>
  </div>
</template>
