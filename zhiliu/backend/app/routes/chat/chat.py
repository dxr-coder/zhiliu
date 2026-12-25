"""聊天路由"""
import json
import queue
import threading
import time
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse, JSONResponse
from app.deps import get_current_user
from app.services.shared.cache import get_cached_answer, set_cached_answer, get_semantic_cached, set_semantic_cached
from app.services.shared import hotlist
from app.services.chat import stream_ctx
from app.services.chat.graph import invoke_agent
from app.services.chat.conversation import (
    get_conversation_messages, generate_title, update_conversation_title,
    save_message, is_conversation_owner,
)
from app.services.chat.query_rewriter import rewrite_query
from app.services.chat.summarizer import maybe_summarize
from app.services.chat.agents.function_agent import set_request
from app.services.shared.masker import mask_sensitive
from app.services.observability.auditor import check_sensitive, log_audit
from app.services.quality.ab_test import get_variant
from app.services.rag.retriever import ab_variant_var
from app.logger import get_logger

log = get_logger(__name__)

router = APIRouter(prefix="/chat", tags=["聊天"])

# ========== 私有辅助函数 ==========

def _build_history(conversation_id: int | None, user_id: int) -> list[dict]:
    """拼历史消息；超过阈值自动压缩成摘要"""
    if not conversation_id:
        return []
    history = get_conversation_messages(conversation_id, user_id)
    if not history:
        return []
    raw = [{"role": m["role"], "content": m["content"]} for m in history]
    return maybe_summarize(conversation_id, raw)

def _pipeline(request: Request, user: dict, message: str,
              history_messages: list, conversation_id: int | None) -> dict:
    """
    核心管线：查询改写 → 敏感词拦截 → AB 分流 → 调 Agent 图 → 脱敏 → 落库 → 写缓存
    返回 {"response_text", "agent_name", "result", "assistant_msg_id"}
    """
    # 敏感词拦截（先拦，避免被拦截的消息还去调 LLM 改写）
    blocked = check_sensitive(message)
    if blocked:
        log_audit(user['user_id'], 'sensitive_blocked', f'命中敏感词「{blocked}」: {message[:50]}')
        return {"blocked": True}

    # 查询改写（后面调 Agent 都用改写后的问法）
    rewrite_result = rewrite_query(message, history_messages)
    rewritten = rewrite_result["rewritten"]

    # AB 分流：结果塞进 ContextVar，检索漏斗 hybrid_search 统一消费（B 组 top_k+2）
    ab_variant_var.set(get_variant(user['user_id']))

    # 调用多 Agent 图（user_id 传入 state，ticket_agent 建单时需要）
    # raw_message=改写前原文：路由/KB放行关键词必须看原文，改写会洗掉"统计/变更"这类意图词
    set_request(request)
    result = invoke_agent(history_messages, rewritten, user_id=user['user_id'],
                          raw_message=message)
    response_text = mask_sensitive(result["response"])
    agent_name = result["agent_name"]

    # agent 结果挂到 request.state，中间件落库时取走
    request.state.trace_info = {
        "agent_name": agent_name,
        "sentiment": result.get("sentiment"),
        "intent": result.get("intent"),
        "sent_citations": result.get("sent_citations") or [],
    }

    # 落库
    assistant_msg_id = None
    if conversation_id:
        save_message(conversation_id, 'user', message)
        assistant_msg_id = save_message(conversation_id, "assistant", response_text,
                                        agent_name=agent_name,
                                        source=result.get("source"),
                                        citations=result.get("citations"))
        # 自动生成标题（仅首次对话时）
        try:
            msgs = get_conversation_messages(conversation_id, user['user_id'])
            if msgs is not None and len(msgs) <= 2:
                title = generate_title(message)
                update_conversation_title(conversation_id, user['user_id'], title)
        except Exception:
            pass

    # 写缓存
    set_cached_answer(user['user_id'], message, response_text)
    set_semantic_cached(user['user_id'], message, response_text)
    hotlist.hit(message)  # 首答也计热度（缓存命中分支另有计数）

    return {
        "response_text": response_text,
        "agent_name": agent_name,
        "result": result,
        "assistant_msg_id": assistant_msg_id,
    }

def _sse(obj: dict) -> str:
    """JSONL 事件行（协议见 stream_ctx 模块头）"""
    return json.dumps(obj, ensure_ascii=False) + "\n"


def _flush_text_events(agent_name: str, text: str, source: str = "",
                       message_id: int | None = None, status: str = "ok",
                       citations: list = None):
    """非流式路径（缓存/拦截/错误）按协议整段吐出：meta → 分片 token → done"""
    yield _sse({"type": "meta", "agent_name": agent_name, "source": source,
                "citations": citations or [], "message_id": None})
    for i in range(0, len(text), 120):
        yield _sse({"type": "token", "text": text[i:i + 120]})
    yield _sse({"type": "done", "message_id": message_id, "status": status})


# ========== 路由 ==========

@router.get('/stream')
def chat_stream_route(request: Request, message: str, conversation_id: int = None,
                      user=Depends(get_current_user)):
    """聊天主入口（真流式 JSONL 协议）：
    meta → token×N → (correction)? → done
    缓存命中/敏感拦截走整段吐出；正常路径工作线程跑管线，answer_llm 逐 token 入队。
    """
    if conversation_id and not is_conversation_owner(conversation_id, user['user_id']):
        return JSONResponse(status_code=404, content={"detail": "对话不存在"})

    # ---- 快速路径：缓存命中（无生成，直接整段吐） ----
    try:
        cached = get_cached_answer(user['user_id'], message)
        agent = "cache"
        if not cached:
            cached = get_semantic_cached(user['user_id'], message)
            agent = "semantic_cache"
        if cached:
            hotlist.hit(message)
            return StreamingResponse(
                _flush_text_events(agent, cached, source="cache"),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    except Exception as e:
        log.error("缓存读取失败，走正常管线", extra={"err": str(e)[:200]})

    # ---- 主路径：工作线程跑管线（流式 token 经队列回传） ----
    q: queue.Queue = queue.Queue()

    def worker():
        try:
            stream_ctx.set_stream(q, {})
            history_messages = _build_history(conversation_id, user['user_id'])
            out = _pipeline(request, user, message, history_messages, conversation_id)
            q.put(("result", out))
        except Exception as e:
            log.error("聊天请求处理失败", extra={"err": str(e)[:200]})
            q.put(("error", str(e)[:200]))
        finally:
            stream_ctx.clear_stream()
            q.put(("end", None))

    threading.Thread(target=worker, daemon=True).start()

    def gen():
        meta_sent = False
        result = None
        failed = False
        while True:
            kind, payload = q.get()
            if kind == "meta":
                meta_sent = True
                yield _sse({"type": "meta", "message_id": None, **payload})
            elif kind == "token":
                yield _sse({"type": "token", "text": payload})
            elif kind == "correction":
                yield _sse({"type": "correction", "text": payload})
            elif kind == "result":
                result = payload
                if result.get("blocked"):
                    yield _sse({"type": "meta", "agent_name": "sensitive", "source": "",
                                "citations": [], "message_id": None})
                    yield _sse({"type": "token",
                                "text": "您的消息包含敏感内容，已拦截。如有问题请联系管理员。"})
                elif not meta_sent:
                    # 未走流式生成的路径（function/ticket 工具链）：补 meta + 整段 token
                    yield _sse({"type": "meta",
                                "agent_name": result.get("agent_name") or "assistant",
                                "source": (result.get("result") or {}).get("source", ""),
                                "citations": (result.get("result") or {}).get("citations", []),
                                "message_id": None})
                    text = result.get("response_text") or ""
                    for i in range(0, len(text), 120):
                        yield _sse({"type": "token", "text": text[i:i + 120]})
            elif kind == "error":
                failed = True
                if not meta_sent:
                    yield _sse({"type": "meta", "agent_name": "error", "source": "",
                                "citations": [], "message_id": None})
                    yield _sse({"type": "token", "text": "抱歉，系统繁忙，请稍后再试。"})
            elif kind == "end":
                break
        mid = (result or {}).get("assistant_msg_id")
        status = "error" if failed else "ok"
        if result and result.get("blocked"):
            status = "sensitive"
        yield _sse({"type": "done", "message_id": mid, "status": status})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
