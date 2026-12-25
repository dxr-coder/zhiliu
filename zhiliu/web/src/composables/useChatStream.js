/**
 * useChatStream — SSE 流式对话（JSONL 事件协议，与后端 stream_ctx 对齐）
 * 协议：每行一个 JSON 事件——
 *   {"type":"meta","agent_name","source","citations","message_id":null}
 *   {"type":"token","text"}                 增量文本
 *   {"type":"correction","text"}            评分不过，整段替换已吐内容
 *   {"type":"done","message_id","status"}   收尾（message_id 此刻才落库可知）
 * 滚动：rAF 批量（每帧最多滚一次）
 * 首发自动建会话；onFinished 刷新侧栏标题
 */
import { ref, nextTick } from 'vue'
import api from '../api'

export function useChatStream(containerRef, { onNewConversation, onFinished } = {}) {
  const messages = ref([])
  const loading = ref(false)
  const error = ref('')

  let scrollScheduled = false
  const scrollToBottom = () => {
    if (scrollScheduled) return
    scrollScheduled = true
    requestAnimationFrame(async () => {
      scrollScheduled = false
      await nextTick()
      const node = containerRef.value
      if (node) node.scrollTop = node.scrollHeight
    })
  }

  const send = async (text, conversationIdRef) => {
    if (!text.trim() || loading.value) return
    const userMsg = text.trim()
    messages.value.push({ role: 'user', content: userMsg })
    error.value = ''
    loading.value = true
    scrollToBottom()

    let convId = typeof conversationIdRef === 'object' && 'value' in conversationIdRef
      ? conversationIdRef.value
      : conversationIdRef

    if (!convId) {
      try {
        const res = await api.post('/conversations')
        convId = res.data.id
        if (conversationIdRef && typeof conversationIdRef === 'object' && 'value' in conversationIdRef) {
          conversationIdRef.value = convId
        }
        onNewConversation?.(convId)
      } catch (e) {
        error.value = '创建对话失败'
        messages.value.pop()
        loading.value = false
        return
      }
    }

    messages.value.push({ role: 'assistant', content: '', agent_name: '' })
    const idx = messages.value.length - 1

    try {
      const token = localStorage.getItem('token')
      const url = `/chat/stream?message=${encodeURIComponent(userMsg)}&conversation_id=${convId}`
      const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
      if (!res.ok) throw new Error(`请求失败 (${res.status})`)

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''

      const handleLine = (line) => {
        if (!line) return
        let ev
        try {
          ev = JSON.parse(line)
        } catch (_) {
          return // 脏行忽略（协议保证每行都是 JSON）
        }
        if (ev.type === 'meta') {
          messages.value[idx].agent_name = ev.agent_name
          if (ev.source) messages.value[idx].source = ev.source
          if (ev.citations) messages.value[idx].citations = ev.citations
        } else if (ev.type === 'token') {
          messages.value[idx].content += ev.text || ''
        } else if (ev.type === 'correction') {
          messages.value[idx].content = ev.text || '' // 评分重试/拦截：整段替换
        } else if (ev.type === 'done') {
          if (ev.message_id) messages.value[idx].id = ev.message_id
        }
      }

      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        let nl
        while ((nl = buffer.indexOf('\n')) !== -1) {
          handleLine(buffer.slice(0, nl))
          buffer = buffer.slice(nl + 1)
        }
        scrollToBottom()
      }
      if (buffer) handleLine(buffer) // 尾行可能没有换行符
      scrollToBottom()
    } catch (e) {
      error.value = e.message || '网络错误，请重试'
      const i = messages.value.indexOf(messages.value[idx])
      if (i >= 0) messages.value.splice(i, 1)
    } finally {
      loading.value = false
      onFinished?.()
    }
  }

  const clear = () => { messages.value = []; error.value = '' }

  return { messages, loading, error, send, scrollToBottom, clear }
}
