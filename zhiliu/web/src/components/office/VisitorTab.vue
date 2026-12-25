<script setup>
/**
 * 访客预约 Tab：登记 → 到访 → 离开（仅接待人/管理员可推进）
 * 数据流：javaApi GET/POST /visitors + POST /{id}/transition
 */
import { ref, onMounted } from 'vue'
import { javaApi } from '../../api/java'
import { toast } from '../../composables/useToast'

const visitors = ref([])
const form = ref({ visitorName: '', phone: '', expectAt: '', location: '', purpose: '' })
const V_STATUS = { expected: '待到访', arrived: '已到访', left: '已离开', cancelled: '已取消' }

const load = async () => {
  try {
    const r = await javaApi.get('/visitors')
    visitors.value = r.data.data || []
  } catch { /* 静默 */ }
}

const create = async () => {
  if (!form.value.visitorName || !form.value.expectAt) {
    toast.error('姓名和到访时间必填')
    return
  }
  try {
    await javaApi.post('/visitors', { ...form.value, expectAt: form.value.expectAt.replace(' ', 'T') })
    toast.success('已登记')
    form.value = { visitorName: '', phone: '', expectAt: '', location: '', purpose: '' }
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '登记失败') }
}

const transition = async (id, to) => {
  try {
    await javaApi.post(`/visitors/${id}/transition`, { toStatus: to })
    toast.success('已更新')
    load()
  } catch (e) { toast.error(e.response?.data?.msg || '操作失败') }
}

onMounted(load)
</script>

<template>
  <div class="grid lg:grid-cols-3 gap-6">
    <!-- 登记表单 -->
    <div class="p-5 rounded-2xl border border-line bg-surface space-y-3 h-fit">
      <h3 class="font-medium">登记访客</h3>
      <input v-model="form.visitorName" placeholder="访客姓名 *" class="w-full px-3 py-2 rounded-lg border border-line bg-transparent text-sm" />
      <input v-model="form.phone" placeholder="手机号" class="w-full px-3 py-2 rounded-lg border border-line bg-transparent text-sm" />
      <input v-model="form.expectAt" type="datetime-local" class="w-full px-3 py-2 rounded-lg border border-line bg-transparent text-sm" />
      <input v-model="form.location" placeholder="楼层/位置（如 3F-A 前台）" class="w-full px-3 py-2 rounded-lg border border-line bg-transparent text-sm" />
      <input v-model="form.purpose" placeholder="来访事由" class="w-full px-3 py-2 rounded-lg border border-line bg-transparent text-sm" />
      <button class="w-full py-2 rounded-lg bg-brand text-white text-sm" @click="create">登记</button>
    </div>

    <!-- 列表 -->
    <div class="lg:col-span-2 p-5 rounded-2xl border border-line bg-surface">
      <h3 class="font-medium mb-3">访客列表</h3>
      <div v-if="!visitors.length" class="text-sm text-ink-faint">暂无访客</div>
      <ul v-else class="space-y-2">
        <li v-for="v in visitors" :key="v.id" class="flex items-center gap-3 p-3 rounded-xl border border-line text-sm">
          <div class="flex-1 min-w-0">
            <span class="font-medium">{{ v.visitorName }}</span>
            <span class="ml-2 px-1.5 py-0.5 rounded text-[11px]"
                  :class="v.status === 'expected' ? 'bg-amber-500/15 text-amber-600' : v.status === 'arrived' ? 'bg-emerald-500/15 text-emerald-600' : 'bg-gray-100'">
              {{ V_STATUS[v.status] || v.status }}
            </span>
            <div class="text-xs text-ink-3 mt-0.5">
              {{ String(v.expectAt).replace('T', ' ').slice(0, 16) }} · {{ v.location || '未填位置' }} · {{ v.purpose || '' }}
            </div>
          </div>
          <div class="flex gap-1.5 shrink-0">
            <button v-if="v.status === 'expected'" class="px-2.5 py-1 rounded border border-line text-xs"
                    @click="transition(v.id, 'arrived')">到访</button>
            <button v-if="v.status === 'arrived'" class="px-2.5 py-1 rounded border border-line text-xs"
                    @click="transition(v.id, 'left')">离开</button>
            <button v-if="v.status === 'expected'" class="px-2.5 py-1 rounded border border-line text-xs text-ink-3"
                    @click="transition(v.id, 'cancelled')">取消</button>
          </div>
        </li>
      </ul>
    </div>
  </div>
</template>
