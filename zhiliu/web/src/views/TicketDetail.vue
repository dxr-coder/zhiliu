<script setup>
/**
 * 工单详情页 /tickets/:id
 * 数据流：javaApi GET /tickets/{id} + /tickets/{id}/events → 渲染头部/SLA倒计时/事件时间线
 *        操作：POST /tickets/{id}/transition（状态机按钮按 TRANSITIONS 白名单出）
 *        评价：resolved/closed 且是自己的单 → CsatModal → POST /csat/{id}（Python）
 */
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { javaApi, javaLoggedIn } from '../api/java'
import api from '../api'
import { toast } from '../composables/useToast'
import CsatModal from '../components/ui/CsatModal.vue'

const route = useRoute()
const router = useRouter()

const ticket = ref(null)
const events = ref([])
const loading = ref(true)
const notFound = ref(false)
const csatOpen = ref(false)
const csatDone = ref(false)
const now = ref(Date.now())
let timer = null

const TKT_STATUS = { triage:"分诊中", assigned:"已受理", in_progress:"处理中", waiting_user:"等你补充", waiting_third:"等第三方", escalated:"已升级", resolved:"已解决", closed:"已关闭", rejected:"已驳回", duplicate:"已合并" }
const TKT_PRI = { p0:"紧急", p1:"高", p2:"中", p3:"低" }
const TKT_CAT = { "it.network":"IT网络", "it.hardware":"IT硬件", hr:"人事", finance:"财务", admin:"行政" }
const EVENT_CN = { created:"创建", assigned:"受理", in_progress:"处理中", waiting_user:"等用户补充",
  waiting_third:"等第三方", escalated:"升级", resolved:"解决", closed:"关闭", rejected:"驳回",
  duplicate:"合并", reopen:"重开" }

// 与 TicketService.TRANSITIONS 同步的状态机白名单
const TRANSITIONS = {
  triage: ["assigned", "rejected", "duplicate"],
  assigned: ["in_progress", "escalated", "rejected"],
  in_progress: ["waiting_user", "waiting_third", "escalated", "resolved"],
  waiting_user: ["in_progress"],
  waiting_third: ["in_progress"],
  escalated: ["in_progress", "resolved"],
  resolved: ["closed", "in_progress"],
  closed: ["reopen"],
  rejected: [], duplicate: [],
}

const actions = computed(() => {
  const t = ticket.value
  if (!t) return []
  return (TRANSITIONS[t.status] || []).map((s) => ({
    to: s, label: EVENT_CN[s] || s,
    danger: s === 'rejected' || s === 'escalated',
  }))
})

const slaLeft = computed(() => {
  const t = ticket.value
  if (!t || !t.slaDeadline || ['closed', 'resolved', 'rejected', 'duplicate'].includes(t.status)) return null
  const ms = new Date(t.slaDeadline.replace(' ', 'T')).getTime() - now.value
  if (ms <= 0) return { text: '已超时', over: true }
  const h = Math.floor(ms / 3600000)
  const m = Math.floor((ms % 3600000) / 60000)
  return { text: h > 0 ? `${h}小时${m}分` : `${m}分钟`, over: false }
})

const canRate = computed(() => {
  const t = ticket.value
  return t && (t.status === 'resolved' || t.status === 'closed') && !csatDone.value
})

const load = async () => {
  loading.value = true
  notFound.value = false
  try {
    const [tk, ev] = await Promise.allSettled([
      javaApi.get('/tickets/' + route.params.id),
      javaApi.get('/tickets/' + route.params.id + '/events'),
    ])
    if (tk.status === 'fulfilled' && tk.value.data?.code === 200 && tk.value.data.data) {
      ticket.value = tk.value.data.data
    } else {
      notFound.value = true
      return
    }
    events.value = (ev.status === 'fulfilled' && ev.value.data?.data) || []
    // 已评过？纯 Java 会话（无 Python token）跳过探测；探测 401 不触发强退（silent401）
    if (localStorage.getItem('token')) {
      try {
        const cs = await api.get('/csat/' + route.params.id, { silent401: true })
        if (cs.data && cs.data.id) csatDone.value = true
      } catch { /* 没评过 / 会话失效：视为可评，不打断工单详情 */ }
    }
  } finally {
    loading.value = false
  }
}

const doTransition = async (to) => {
  const reason = to === 'rejected' ? (window.prompt('驳回原因（可选）') || '') : ''
  try {
    await javaApi.post(`/tickets/${ticket.value.id}/transition`, { toStatus: to, reason })
    toast.success(`已${EVENT_CN[to] || to}`)
    await load()
  } catch (e) {
    toast.error(e.response?.data?.msg || e.response?.data?.detail || '操作失败')
  }
}

onMounted(() => {
  if (!javaLoggedIn()) { router.replace('/office'); return }
  load()
  timer = setInterval(() => { now.value = Date.now() }, 30000)
})
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div class="max-w-3xl mx-auto px-4 py-6">
    <button class="text-sm text-ink-3 hover:text-ink mb-4" @click="router.push('/office')">← 返回工作台</button>

    <div v-if="loading" class="text-sm text-ink-faint">加载中…</div>
    <div v-else-if="notFound" class="text-sm text-ink-faint">工单不存在或无权查看</div>

    <template v-else-if="ticket">
      <!-- 头部 -->
      <div class="rounded-2xl border border-line bg-surface p-5">
        <div class="flex items-start justify-between gap-3">
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <span class="font-mono text-xs text-ink-3">{{ ticket.ticketNo }}</span>
              <span class="px-2 py-0.5 rounded text-xs bg-gray-100">{{ TKT_STATUS[ticket.status] }}</span>
              <span class="px-2 py-0.5 rounded text-xs"
                    :class="ticket.priority === 'p0' || ticket.priority === 'p1' ? 'bg-red-500/15 text-red-600' : 'bg-gray-100'">
                {{ TKT_PRI[ticket.priority] || ticket.priority }}
              </span>
            </div>
            <h1 class="text-lg font-semibold text-ink mt-2">{{ ticket.title }}</h1>
            <p class="text-xs text-ink-3 mt-1">{{ TKT_CAT[ticket.category] || ticket.category }} · 来源 {{ ticket.source }} · {{ (ticket.createdAt || '').replace('T', ' ').slice(0, 16) }}</p>
          </div>
          <!-- SLA 倒计时 -->
          <div v-if="slaLeft" class="text-right shrink-0">
            <div class="text-[11px] text-ink-3">SLA 剩余</div>
            <div class="text-sm font-semibold tabular-nums" :class="slaLeft.over ? 'text-red-600' : 'text-ink'">
              {{ slaLeft.text }}
            </div>
          </div>
        </div>
        <div v-if="ticket.resolution" class="mt-3 p-3 rounded-xl bg-body text-sm text-ink-2">
          <span class="text-xs text-ink-3">处理说明：</span>{{ ticket.resolution }}
        </div>
        <!-- 操作按钮（状态机白名单） -->
        <div v-if="actions.length" class="mt-4 flex flex-wrap gap-2">
          <button v-for="a in actions" :key="a.to"
                  class="px-3 py-1.5 rounded-lg text-xs border transition"
                  :class="a.danger ? 'border-red-500/40 text-red-600 hover:bg-red-500/10' : 'border-line hover:border-ink-3/50'"
                  @click="doTransition(a.to)">{{ a.label }}</button>
          <button v-if="canRate" class="px-3 py-1.5 rounded-lg text-xs border border-brand/40 text-brand hover:bg-brand/10"
                  @click="csatOpen = true">⭐ 服务评分</button>
        </div>
      </div>

      <!-- 事件时间线 -->
      <div class="rounded-2xl border border-line bg-surface p-5 mt-4">
        <h2 class="text-sm font-medium text-ink mb-3">处理时间线</h2>
        <div v-if="!events.length" class="text-sm text-ink-faint">暂无事件</div>
        <ol v-else class="relative border-l border-line ml-2 space-y-4 pl-4">
          <li v-for="e in events" :key="e.id">
            <span class="absolute -left-1.5 mt-1.5 w-2.5 h-2.5 rounded-full"
                  :class="e.toStatus === 'escalated' ? 'bg-red-500' : 'bg-brand'"></span>
            <div class="text-sm">
              <span class="font-medium text-ink">{{ EVENT_CN[e.toStatus] || e.toStatus }}</span>
              <span v-if="e.fromStatus" class="text-ink-3 text-xs">（{{ EVENT_CN[e.fromStatus] || e.fromStatus }} →）</span>
            </div>
            <div class="text-xs text-ink-3">
              {{ (e.createdAt || '').replace('T', ' ').slice(0, 16) }}
              <span v-if="e.reason"> · {{ e.reason }}</span>
            </div>
          </li>
        </ol>
      </div>
    </template>

    <!-- CSAT 评价弹窗 -->
    <CsatModal v-if="ticket" v-model="csatOpen" :ticket-id="ticket.id"
               @done="csatDone = true" />
  </div>
</template>
