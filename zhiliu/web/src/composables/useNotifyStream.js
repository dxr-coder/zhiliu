/**
 * 实时通知流（SSE over fetch）
 * 数据流：Python /events/stream ← Redis pub/sub ← Java NoticeService.push / 事件消费组 fan-out
 *        → 本 composable 解析 `data: {json}` 行 → onEvent 回调（toast / 未读角标刷新）
 * 为什么 fetch 不用 EventSource：EventSource 带不了 Authorization 头，登录态 SSE 必须手写读流。
 * 断线 3s 自动重连；`: ping` 心跳行忽略；stop() 中止并退出循环。
 */
import { ref } from 'vue'

export function useNotifyStream(onEvent) {
  const connected = ref(false)
  let stopped = false
  let controller = null

  async function start() {
    while (!stopped) {
      const token = localStorage.getItem('token')
      if (!token) return // 未登录不建连（登录后 AppShell 重新挂载会再调 start）
      try {
        controller = new AbortController()
        const res = await fetch('/events/stream', {
          headers: { Authorization: `Bearer ${token}` },
          signal: controller.signal,
        })
        if (!res.ok || !res.body) throw new Error(`SSE ${res.status}`)
        connected.value = true
        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buf = ''
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          buf += decoder.decode(value, { stream: true })
          let idx
          while ((idx = buf.indexOf('\n\n')) !== -1) {
            const block = buf.slice(0, idx)
            buf = buf.slice(idx + 2)
            for (const line of block.split('\n')) {
              if (line.startsWith('data: ')) {
                try {
                  onEvent && onEvent(JSON.parse(line.slice(6)))
                } catch { /* 单条脏数据忽略 */ }
              }
              // ": ping" / ": connected" 心跳与注释行直接忽略
            }
          }
        }
      } catch {
        /* 断线走重连 */
      }
      connected.value = false
      if (stopped) break
      await new Promise((r) => setTimeout(r, 3000))
    }
  }

  function stop() {
    stopped = true
    if (controller) controller.abort()
  }

  return { connected, start, stop }
}
