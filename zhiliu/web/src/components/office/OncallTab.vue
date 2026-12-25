<script setup>
/**
 * 值班 Tab：今日值班 + 每日打卡（Redis Bitmap）+ 管理端排班
 * 数据流：javaApi GET /oncall/on-duty · POST /oncall/checkin · GET /oncall/checkin-today
 *        管理端：GET/POST /oncall/shifts?date=
 */
import { ref, onMounted, computed } from 'vue'
import { javaApi } from '../../api/java'
import { toast } from '../../composables/useToast'

const props = defineProps({ isAdmin: { type: Boolean, default: false } })

const today = new Date().toISOString().slice(0, 10)
const onDuty = ref(null)
const checkin = ref({ checked: false, total: 0 })
const shifts = ref([])
const users = ref([])
const form = ref({ shiftDate: today, shiftCode: 'full', userId: null })
const loading = ref(false)

const SHIFT_CN = { am: '上午班', pm: '下午班', full: '全天' }

const load = async () => {
  try {
    const [d, c] = await Promise.allSettled([
      javaApi.get('/oncall/on-duty'),
      javaApi.get('/oncall/checkin-today'),
    ])
    onDuty.value = d.status === 'fulfilled' ? d.value.data.data : null
    checkin.value = c.status === 'fulfilled' ? (c.value.data.data || { checked: false, total: 0 })
      : { checked: false, total: 0 }
    if (props.isAdmin) {
      const [s, u] = await Promise.allSettled([
        javaApi.get('/oncall/shifts', { params: { date: form.value.shiftDate } }),
        javaApi.get('/users'),
      ])
      shifts.value = s.status === 'fulfilled' ? (s.value.data.data || []) : []
      users.value = u.status === 'fulfilled' ? (u.value.data.data || []) : []
    }
  } catch { /* 静默 */ }
}

const doCheckin = async () => {
  try {
    const r = await javaApi.post('/oncall/checkin')
    checkin.value = r.data.data || checkin.value
    toast.success('打卡成功（Redis 位图记录）')
  } catch (e) { toast.error(e.response?.data?.msg || '打卡失败') }
}

const saveShift = async () => {
  if (!form.value.userId) { toast.error('选择值班人'); return }
  loading.value = true
  try {
    await javaApi.post('/oncall/shifts', {
      ...form.value,
      shiftDate: form.value.shiftDate,
      userId: Number(form.value.userId),
    })
    toast.success('排班已保存（同班次重复提交=换人）')
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '保存失败') }
  finally { loading.value = false }
}

const userName = (id) => {
  const u = users.value.find((x) => x.id === id || x.userId === id)
  return u ? (u.realName || u.username) : ('#' + id)
}

onMounted(load)
</script>

<template>
  <div class="grid lg:grid-cols-3 gap-6">
    <!-- 今日值班 + 打卡 -->
    <div class="space-y-4">
      <div class="p-5 rounded-2xl border border-line bg-surface">
        <h3 class="font-medium mb-2">今日值班</h3>
        <div v-if="onDuty && onDuty.on_duty" class="text-sm">
          值班人：<span class="font-medium text-brand">{{ userName(onDuty.user_id) }}</span>
          <span class="text-xs text-ink-3 ml-1">SLA 破线会自动通知值班人</span>
        </div>
        <div v-else class="text-sm text-ink-faint">今日无人值班（管理端可排班）</div>
      </div>
      <div class="p-5 rounded-2xl border border-line bg-surface">
        <h3 class="font-medium mb-2">每日打卡</h3>
        <div class="text-sm text-ink-3 mb-3">
          今日已打卡 <span class="text-ink font-semibold">{{ checkin.total || 0 }}</span> 人
          · Redis Bitmap 按 user_id 置位
        </div>
        <button v-if="!checkin.checked"
                class="px-4 py-2 rounded-lg bg-brand text-white text-sm"
                @click="doCheckin">打卡上班</button>
        <span v-else class="text-sm text-emerald-600">✓ 已打卡</span>
      </div>
    </div>

    <!-- 排班（admin） -->
    <div v-if="isAdmin" class="lg:col-span-2 p-5 rounded-2xl border border-line bg-surface">
      <div class="flex items-center justify-between mb-3">
        <h3 class="font-medium">排班管理</h3>
        <input v-model="form.shiftDate" type="date" class="px-2 py-1.5 rounded-lg border border-line bg-transparent text-sm" />
      </div>
      <div class="flex gap-2 mb-4">
        <select v-model="form.shiftCode" class="px-3 py-2 rounded-lg border border-line bg-transparent text-sm">
          <option value="full">全天</option>
          <option value="am">上午班</option>
          <option value="pm">下午班</option>
        </select>
        <select v-model="form.userId" class="flex-1 px-3 py-2 rounded-lg border border-line bg-transparent text-sm">
          <option :value="null" disabled>选择值班人</option>
          <option v-for="u in users" :key="u.id" :value="u.id">{{ u.realName || u.username }}</option>
        </select>
        <button class="px-4 py-2 rounded-lg bg-brand text-white text-sm disabled:opacity-50"
                :disabled="loading" @click="saveShift">保存</button>
      </div>
      <div v-if="!shifts.length" class="text-sm text-ink-faint">该日暂无排班</div>
      <ul v-else class="space-y-2">
        <li v-for="s in shifts" :key="s.id" class="flex items-center justify-between p-3 rounded-xl border border-line text-sm">
          <span>{{ SHIFT_CN[s.shiftCode] || s.shiftCode }}</span>
          <span class="font-medium">{{ userName(s.userId) }}</span>
        </li>
      </ul>
    </div>
  </div>
</template>
