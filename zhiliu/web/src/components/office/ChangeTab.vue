<script setup>
/**
 * 变更管理 Tab（ITIL change）：提交 → 审批 → 排期 → 实施 → 关闭
 * 数据流：javaApi GET/POST /changes + POST /{id}/transition {toStatus}
 * 状态机与后端 ChangeService.TRANSITIONS 同步；审批按钮按角色后端校验（403 兜底）
 */
import { ref, onMounted } from 'vue'
import { javaApi } from '../../api/java'
import { toast } from '../../composables/useToast'

const changes = ref([])
const showForm = ref(false)
const form = ref({ title: '', type: 'standard', description: '', windowStart: '', windowEnd: '', rollbackPlan: '', risk: 'low' })
const C_STATUS = { draft: '草稿', pending_approval: '待审批', approved: '已通过', scheduled: '已排期', implemented: '已实施', closed: '已关闭', rejected: '已驳回' }
const C_TYPE = { standard: '标准', emergency: '紧急' }
const C_RISK = { low: '低', medium: '中', high: '高' }

const TRANSITIONS = {
  draft: [['pending_approval', '提交审批'], ['rejected', '取消']],
  pending_approval: [['approved', '批准'], ['rejected', '驳回']],
  approved: [['scheduled', '排期'], ['rejected', '撤回']],
  scheduled: [['implemented', '标记实施'], ['rejected', '撤回']],
  implemented: [['closed', '验收关闭']],
  resolved: [], closed: [], rejected: [],
}

const actionsFor = (s) => (TRANSITIONS[s] || []).map(([to, label]) => ({ to, label }))

const load = async () => {
  try {
    const r = await javaApi.get('/changes')
    changes.value = r.data.data || []
  } catch { /* 静默 */ }
}

const create = async () => {
  if (!form.value.title || !form.value.windowStart || !form.value.windowEnd || !form.value.rollbackPlan) {
    toast.error('标题/窗口/回滚方案必填（ITIL 三要素）')
    return
  }
  try {
    await javaApi.post('/changes', {
      ...form.value,
      windowStart: form.value.windowStart.replace(' ', 'T'),
      windowEnd: form.value.windowEnd.replace(' ', 'T'),
    })
    toast.success('变更已提交审批')
    showForm.value = false
    form.value = { title: '', type: 'standard', description: '', windowStart: '', windowEnd: '', rollbackPlan: '', risk: 'low' }
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '提交失败') }
}

const transition = async (id, to) => {
  try {
    await javaApi.post(`/changes/${id}/transition`, { toStatus: to })
    toast.success('已更新')
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '操作失败') }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="flex items-center justify-between mb-4">
      <p class="text-sm text-ink-3">ITIL 变更全生命周期（标准/紧急 · 窗口 + 回滚方案必填）</p>
      <button class="px-4 py-2 rounded-lg bg-brand text-white text-sm" @click="showForm = !showForm">
        {{ showForm ? '收起' : '+ 提交变更' }}
      </button>
    </div>

    <!-- 提交表单 -->
    <div v-if="showForm" class="p-5 rounded-2xl border border-line bg-surface mb-4 grid sm:grid-cols-2 gap-3">
      <input v-model="form.title" placeholder="变更标题 *" class="px-3 py-2 rounded-lg border border-line bg-transparent text-sm sm:col-span-2" />
      <select v-model="form.type" class="px-3 py-2 rounded-lg border border-line bg-transparent text-sm">
        <option value="standard">标准变更</option>
        <option value="emergency">紧急变更</option>
      </select>
      <select v-model="form.risk" class="px-3 py-2 rounded-lg border border-line bg-transparent text-sm">
        <option value="low">低风险</option>
        <option value="medium">中风险</option>
        <option value="high">高风险</option>
      </select>
      <input v-model="form.windowStart" type="datetime-local" class="px-3 py-2 rounded-lg border border-line bg-transparent text-sm" placeholder="窗口开始" />
      <input v-model="form.windowEnd" type="datetime-local" class="px-3 py-2 rounded-lg border border-line bg-transparent text-sm" placeholder="窗口结束" />
      <textarea v-model="form.description" placeholder="变更内容" rows="2" class="px-3 py-2 rounded-lg border border-line bg-transparent text-sm sm:col-span-2"></textarea>
      <textarea v-model="form.rollbackPlan" placeholder="回滚方案 *" rows="2" class="px-3 py-2 rounded-lg border border-line bg-transparent text-sm sm:col-span-2"></textarea>
      <button class="sm:col-span-2 py-2 rounded-lg bg-brand text-white text-sm" @click="create">提交审批</button>
    </div>

    <!-- 列表 -->
    <div v-if="!changes.length" class="text-sm text-ink-faint">暂无变更单</div>
    <ul v-else class="space-y-3">
      <li v-for="c in changes" :key="c.id" class="p-4 rounded-2xl border border-line bg-surface">
        <div class="flex items-center gap-2 flex-wrap">
          <span class="font-mono text-xs text-ink-3">{{ c.changeNo }}</span>
          <span class="px-2 py-0.5 rounded text-[11px]"
                :class="c.status === 'pending_approval' ? 'bg-amber-500/15 text-amber-600' : c.status === 'rejected' ? 'bg-red-500/15 text-red-600' : 'bg-emerald-500/15 text-emerald-600'">
            {{ C_STATUS[c.status] || c.status }}
          </span>
          <span class="px-2 py-0.5 rounded text-[11px] bg-gray-100">{{ C_TYPE[c.type] || c.type }}</span>
          <span class="px-2 py-0.5 rounded text-[11px] bg-gray-100">风险 {{ C_RISK[c.risk] || c.risk }}</span>
        </div>
        <div class="text-sm font-medium mt-2">{{ c.title }}</div>
        <div class="text-xs text-ink-3 mt-1">
          窗口 {{ String(c.windowStart || '').replace('T', ' ').slice(0, 16) }} ~ {{ String(c.windowEnd || '').replace('T', ' ').slice(0, 16) }}
        </div>
        <div v-if="c.rollbackPlan" class="text-xs text-ink-3 mt-0.5">回滚：{{ c.rollbackPlan }}</div>
        <div v-if="actionsFor(c.status).length" class="mt-3 flex gap-2">
          <button v-for="a in actionsFor(c.status)" :key="a.to"
                  class="px-3 py-1.5 rounded-lg text-xs border border-line hover:border-ink-3/50"
                  @click="transition(c.id, a.to)">{{ a.label }}</button>
        </div>
      </li>
    </ul>
  </div>
</template>
