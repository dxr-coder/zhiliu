"""工单事件总线：Stream 消费组 + 订阅 Set + pub/sub 推送

功能：
  ① 消费组 cg:ai_worker 消费 stream:ticket_events（Java 侧 XADD：建单/迁移/SLA破线）
     → 坐席动态 List feed:tickets（LPUSH+LTRIM 100）
  ② 订阅关系：subs:ticket:{ticket_no} Set(user_id) + 反向 subs:user:{uid}
  ③ 事件 fan-out：SMEMBERS 订阅者 → PUBLISH notify:user:{uid}
数据流向：Java XADD → Redis Stream → 本消费线程 → feed List / Set 订阅者 → pub/sub → Python SSE → 前端
数据形状：事件字段 {type,ticket_no,title,status,priority,actor,at}；feed 元素=同款 JSON 串
出处：黑马点评 Stream 异步落库 + 关注 Feed Set 平移（服务台化：商品上新→工单事件）。
"""
import json
import logging
import threading
import time

from app.services.shared.redis_client import get_redis

log = logging.getLogger("event_bus")

STREAM = "stream:ticket_events"
GROUP = "cg:ai_worker"
WORKER = "worker-1"
FEED_KEY = "feed:tickets"
FEED_MAX = 100

_running = False
_thread: threading.Thread | None = None


# ---------- 订阅关系（Set） ----------

def subscribe_ticket(ticket_no: str, user_id: int) -> None:
    try:
        r = get_redis()
        pipe = r.pipeline(transaction=True)
        pipe.sadd(f"subs:ticket:{ticket_no}", str(user_id))
        pipe.sadd(f"subs:user:{user_id}", ticket_no)
        pipe.execute()
    except Exception:
        pass  # 订阅是旁路功能


def unsubscribe_ticket(ticket_no: str, user_id: int) -> None:
    try:
        r = get_redis()
        pipe = r.pipeline(transaction=True)
        pipe.srem(f"subs:ticket:{ticket_no}", str(user_id))
        pipe.srem(f"subs:user:{user_id}", ticket_no)
        pipe.execute()
    except Exception:
        pass


def my_subscriptions(user_id: int) -> list[str]:
    try:
        return sorted(get_redis().smembers(f"subs:user:{user_id}") or [])
    except Exception:
        return []


# ---------- 消费组 ----------

def _handle(data: dict) -> None:
    """单条事件：写坐席动态 + fan-out 给订阅者。"""
    r = get_redis()
    payload = json.dumps(data, ensure_ascii=False)
    # 坐席实时动态（最新在前）
    pipe = r.pipeline(transaction=True)
    pipe.lpush(FEED_KEY, payload)
    pipe.ltrim(FEED_KEY, 0, FEED_MAX - 1)
    pipe.execute()
    # 订阅者 fan-out
    ticket_no = data.get("ticket_no") or ""
    if ticket_no:
        for uid in r.smembers(f"subs:ticket:{ticket_no}") or []:
            try:
                r.publish(f"notify:user:{uid}", payload)
            except Exception:
                pass


def _ensure_group(r) -> None:
    try:
        r.xgroup_create(STREAM, GROUP, id="$", mkstream=True)  # 创建用 $（末尾）；> 只用于 XREADGROUP
    except Exception as e:
        if "BUSYGROUP" not in str(e):
            raise


def _loop() -> None:
    while _running:
        try:
            r = get_redis()
            _ensure_group(r)
            while _running:
                # block 必须 < 统一连接的 socket_timeout(1s)，否则每次阻塞读都超时重连
                resp = r.xreadgroup(GROUP, WORKER, {STREAM: ">"},
                                    count=10, block=800)
                if not resp:
                    continue
                for _s, messages in resp or []:
                    for mid, data in messages:
                        try:
                            _handle(data)
                            r.xack(STREAM, GROUP, mid)
                        except Exception as e:
                            log.warning("event handle fail: %s", e)
        except Exception as e:
            log.warning("event consumer reconnect in 3s: %s", e)
            time.sleep(3)


def start_consumer() -> None:
    global _running, _thread
    if _running:
        return
    _running = True
    _thread = threading.Thread(target=_loop, daemon=True, name="ticket-event-consumer")
    _thread.start()
    log.info("ticket event consumer started (group=%s)", GROUP)


def stop_consumer() -> None:
    global _running
    _running = False
