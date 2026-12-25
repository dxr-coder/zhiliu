"""真流式上下文：把最终答案的 LLM token 经队列推给 SSE 路由

协议（JSONL，每行一个事件）：
  {"type":"meta","agent_name","source","citations","message_id":null}  —— 首个答案 token 前发出
  {"type":"token","text"}                                              —— 增量文本
  {"type":"correction","text"}                                         —— 评分不过，整段替换（前端覆盖）
  {"type":"done","message_id","status"}                                —— 收尾（带落库后的消息 id）

设计：
  - answer_llm 只有「本请求第一次」真正流式（后续重试静默跑完，靠 correction 替换——
    否则重试的 token 会追加在已吐内容后面造成重复）
  - 队列经 ContextVar 传给工作线程（每线程独立上下文）；没设队列 = 非流式场景（测试/其他接口）走 call_llm
出处：进销存 chat_stream 同款思路（流式生成 + correction 覆盖），协议对齐其 JSONL 事件。
"""
import queue
from contextvars import ContextVar

from app.services.chat.chat import call_llm, chat_stream

_q: ContextVar = ContextVar("stream_q", default=None)
_meta: ContextVar = ContextVar("stream_meta", default=None)


def set_stream(q: "queue.Queue", meta: dict) -> None:
    """工作线程入口调用：挂上队列与 meta 占位（meta 由各 agent 在生成前填充）。"""
    _q.set(q)
    _meta.set(meta)


def clear_stream() -> None:
    _q.set(None)
    _meta.set(None)


def stream_meta(**fields) -> None:
    """agent 在最终生成前填充 meta（agent_name/source/citations）。"""
    m = _meta.get()
    if m is not None:
        m.update(fields)


def emit(kind: str, payload) -> None:
    """往 SSE 队列投事件（非流式上下文静默忽略）。"""
    q = _q.get()
    if q is not None:
        q.put((kind, payload))


def emit_correction(text: str) -> None:
    """评分不过/重试后整段替换——前端用它覆盖已吐内容。"""
    emit("correction", text)


def answer_llm(messages: list, fallback: str = None, task_type: str = "answer",
               max_tokens: int = 4096) -> str:
    """最终答案生成：流式上下文中逐 token 推送；重试调用静默（单次流控）。"""
    q = _q.get()
    if q is None:
        return call_llm(messages, max_tokens=max_tokens, fallback=fallback,
                        task_type=task_type)

    m = _meta.get() or {}
    if not m.get("_emitted"):
        m["_emitted"] = True
        emit("meta", {k: v for k, v in m.items() if not k.startswith("_")})
        # 首次：真流式
        parts = []
        try:
            for tok in chat_stream(messages, task_type=task_type, max_tokens=max_tokens):
                parts.append(tok)
                emit("token", tok)
        except Exception:
            parts = []
        text = "".join(parts)
        if not text:
            text = fallback or "抱歉，系统暂时繁忙，请稍后再试。"
            emit("token", text)
        return text

    # 重试/第二段：静默生成（结果由调用方 decide 是否发 correction）
    return call_llm(messages, max_tokens=max_tokens, fallback=fallback,
                    task_type=task_type)
