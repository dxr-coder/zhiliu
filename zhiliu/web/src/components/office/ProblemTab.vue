<script setup>
/**
 * 问题管理 Tab（ITIL problem + KEDB）：根因调查 → 解决（根因必填）→ 关闭；可关联工单
 * 数据流：javaApi GET/POST /problems + POST /{id}/transition + POST /{id}/link-ticket
 */
import { ref, onMounted } from 'vue'
import { javaApi } from '../../api/java'
import { toast } from '../../composables/useToast'

const problems = ref([])
const showForm = ref(false)
const form = ref({ title: '', ticketNos: '' })
const P_STATUS = { open: '待调查', investigating: '调查中', resolved: '已解决', closed: '已关闭' }

const TRANSITIONS = {
  open: [['investigating', '开始调查'], ['closed', '关闭']],
  investigating: [['resolved', '解决'], ['closed', '关闭']],
  resolved: [['closed', '关闭'], ['investigating', '重开调查']],
  closed: [],
}
const actionsFor = (s) => (TRANSITIONS[s] || []).map(([to, label]) => ({ to, label }))

const load = async () => {
  try {
    const r = await javaApi.get('/problems')
    problems.value = r.data.data || []
  } catch { /* 静默 */ }
}

const create = async () => {
  if (!form.value.title) { toast.error('问题标题必填'); return }
  try {
    await javaApi.post('/problems', {
      title: form.value.title,
      ticketNos: form.value.ticketNos || undefined,
    })
    toast.success('问题单已创建')
    showForm.value = false
    form.value = { title: '', ticketNos: '' }
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '创建失败') }
}

const transition = async (id, to) => {
  let rootCause, workaround
  if (to === 'resolved') {
    rootCause = window.prompt('根因分析（必填——问题管理的核心产出）')
    if (!rootCause) { toast.error('解决必须填写根因'); return }
    workaround = window.prompt('处置方案（选填，填写后入已知错误库 KEDB）') || ''
  }
  try {
    await javaApi.post(`/problems/${id}/transition`, { toStatus: to, rootCause, workaround })
    toast.success('已更新')
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '操作失败') }
}

const linkTicket = async (id) => {
  const ticketNo = window.prompt('要关联的工单号（如 T-2026-1115-12）')
  if (!ticketNo) return
  try {
    await javaApi.post(`/problems/${id}/link-ticket`, { ticketNo: ticketNo.trim() })
    toast.success('已关联')
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '关联失败') }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="flex items-center justify-between mb-4">
      <p class="text-sm text-ink-3">根因调查与已知错误库（KEDB）——解决必须填根因</p>
      <button class="px-4 py-2 rounded-lg bg-brand text-white text-sm" @click="showForm = !showForm">
        {{ showForm ? '收起' : '+ 登记问题' }}
      </button>
    </div>

    <div v-if="showForm" class="p-5 rounded-2xl border border-line bg-surface mb-4 space-y-3">
      <input v-model="form.title" placeholder="问题标题 *" class="w-full px-3 py-2 rounded-lg border border-line bg-transparent text-sm" />
      <input v-model="form.ticketNos" placeholder="关联工单号（选填，逗号分隔）" class="w-full px-3 py-2 rounded-lg border border-line bg-transparent text-sm" />
      <button class="w-full py-2 rounded-lg bg-brand text-white text-sm" @click="create">创建</button>
    </div>

    <div v-if="!problems.length" class="text-sm text-ink-faint">暂无问题单</div>
    <ul v-else class="space-y-3">
      <li v-for="p in problems" :key="p.id" class="p-4 rounded-2xl border border-line bg-surface">
        <div class="flex items-center gap-2 flex-wrap">
          <span class="font-mono text-xs text-ink-3">{{ p.problemNo }}</span>
          <span class="px-2 py-0.5 rounded text-[11px]"
                :class="p.status === 'investigating' ? 'bg-amber-500/15 text-amber-600' : p.status === 'resolved' || p.status === 'closed' ? 'bg-emerald-500/15 text-emerald-600' : 'bg-gray-100'">
            {{ P_STATUS[p.status] || p.status }}
          </span>
          <span v-if="p.isKnownError" class="px-2 py-0.5 rounded text-[11px] bg-brand-soft text-brand">已知错误 KEDB</span>
        </div>
        <div class="text-sm font-medium mt-2">{{ p.title }}</div>
        <div v-if="p.rootCause" class="text-xs text-ink-3 mt-1">根因：{{ p.rootCause }}</div>
        <div v-if="p.workaround" class="text-xs text-ink-3 mt-0.5">处置：{{ p.workaround }}</div>
        <div v-if="p.linkedTickets" class="text-xs text-ink-3 mt-0.5">关联工单：{{ p.linkedTickets }}</div>
        <div class="mt-3 flex gap-2 flex-wrap">
          <button v-for="a in actionsFor(p.status)" :key="a.to"
                  class="px-3 py-1.5 rounded-lg text-xs border border-line hover:border-ink-3/50"
                  @click="transition(p.id, a.to)">{{ a.label }}</button>
          <button class="px-3 py-1.5 rounded-lg text-xs border border-line hover:border-ink-3/50"
                  @click="linkTicket(p.id)">关联工单</button>
        </div>
      </li>
    </ul>
  </div>
</template>
