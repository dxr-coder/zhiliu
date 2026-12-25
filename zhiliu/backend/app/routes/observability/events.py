"""实时事件路由（SSE + 工单订阅）

功能：① GET /events/stream——SSE 长连接，订阅 Redis pub/sub notify:user:{uid} 实时推事件；
      ② 订阅管理——员工订阅/退订工单，工单事件（Java XADD→消费组 fan-out）只推给订阅者。
数据流向：前端 EventSource → 本路由 → Redis pub/sub ← event_bus/Java PUBLISH
数据形状：SSE 行 `data: {json}`；心跳 `: ping` 每 15s；订阅关系存在 Set subs:ticket/subs:user。
"""
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.deps import get_current_user
from app.services.bridge import java_bridge
from app.services.shared.redis_client import get_redis
from app.services.tickets import event_bus

router = APIRouter(prefix="/events", tags=["实时事件"])


class SubscribeIn(BaseModel):
    ticket_no: str = Field(min_length=3, max_length=64)


@router.get("/feed")
def ticket_feed(n: int = 20, user=Depends(get_current_user)):
    """坐席实时动态：最近 n 条工单事件（Stream 消费组写入的 List）。"""
    try:
        rows = get_redis().lrange(event_bus.FEED_KEY, 0, max(n - 1, 0)) or []
        return {"items": [json.loads(x) for x in rows]}
    except Exception:
        return {"items": []}


@router.get("/stream")
def event_stream(user=Depends(get_current_user)):
    """SSE：推当前用户的实时事件（工单动态/通知）。断线由前端自动重连。"""
    uid = user["user_id"]
    channel = f"notify:user:{uid}"

    def gen():
        yield ": connected\n\n"
        try:
            pubsub = get_redis().pubsub()
            pubsub.subscribe(channel)
        except Exception:
            yield "event: error\ndata: {\"detail\":\"redis unavailable\"}\n\n"
            return
        last_ping = time.time()
        try:
            while True:
                msg = pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg and msg.get("type") == "message":
                    yield f"data: {msg['data']}\n\n"
                    last_ping = time.time()
                elif time.time() - last_ping > 15:
                    yield ": ping\n\n"  # 心跳防代理/防火墙掐线
                    last_ping = time.time()
        except GeneratorExit:
            pass  # 客户端断开
        finally:
            try:
                pubsub.close()
            except Exception:
                pass

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


@router.post("/subscribe")
def subscribe(body: SubscribeIn, request: Request, user=Depends(get_current_user)):
    """订阅工单：该工单后续事件（升级/状态变化）会实时推给我。
    归属校验走 Java /tickets/no/{no}（报告人/受理人/坐席角色才可订阅，防订阅他人工单事件）。"""
    resp = java_bridge._call_as_user(request, "GET", f"/tickets/no/{body.ticket_no}")
    if not isinstance(resp, dict):
        raise HTTPException(status_code=503, detail="业务系统不可用")
    if resp.get("code") == 404 or (resp.get("error") and "不存在" in str(resp.get("error"))):
        raise HTTPException(status_code=404, detail="工单不存在")
    if not resp.get("ok"):
        raise HTTPException(status_code=503, detail="业务系统不可用")
    if not (resp.get("data") or {}).get("accessible"):
        raise HTTPException(status_code=403, detail="无权订阅该工单")
    event_bus.subscribe_ticket(body.ticket_no, user["user_id"])
    return {"ticket_no": body.ticket_no, "subscribed": True}


@router.delete("/subscribe/{ticket_no}")
def unsubscribe(ticket_no: str, user=Depends(get_current_user)):
    event_bus.unsubscribe_ticket(ticket_no, user["user_id"])
    return {"ticket_no": ticket_no, "subscribed": False}


@router.get("/subscriptions")
def subscriptions(user=Depends(get_current_user)):
    return {"items": event_bus.my_subscriptions(user["user_id"])}
