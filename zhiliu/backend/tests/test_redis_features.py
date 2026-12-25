"""
Redis 增强功能测试（P1 模块一）

覆盖：R3 热榜 ZSet / R2 eval job 状态中心 / R4 事件消费组（feed+订阅 fan-out）/ R5 订阅 Set
数据流：调用 → redis_client.get_redis() → fake_redis（conftest 统一替换 _conn）→ 断言结构
"""
import json
import time

from app.services.shared import hotlist
from app.services.quality import eval as eval_svc
from app.services.tickets import event_bus


# ========== R3 热榜 ==========

def test_hotlist_hit_and_top(fake_redis):
    hotlist.hit(" VPN 连不上 ")
    hotlist.hit("VPN 连不上")   # 归一化后同 member，热度叠加
    hotlist.hit("打印机脱机")
    items = hotlist.top(10)
    assert items[0]["question"] == "VPN 连不上"
    assert items[0]["score"] == 2
    assert items[1]["score"] == 1


def test_hotlist_fail_open(fake_redis, monkeypatch):
    """Redis 挂了 hit 静默、top 返回空——不影响回答主流程"""
    class Broken:
        def __getattr__(self, name):
            raise ConnectionError("down")
    # hotlist 在模块导入时 from ... import get_redis，补丁要打在使用方模块上
    monkeypatch.setattr("app.services.shared.hotlist.get_redis", lambda: Broken())
    hotlist.hit("任意问题")  # 不抛
    assert hotlist.top(5) == []


# ========== R2 eval job 状态中心 ==========

def test_eval_job_roundtrip(fake_redis):
    job = {"status": "running", "done": 0, "total": 0, "phase": "启动",
           "run_id": None, "error": None, "started_at": time.time()}
    eval_svc._job_put("abc123", job)
    loaded = eval_svc._job_get("abc123")
    assert loaded["status"] == "running"
    assert eval_svc._job_running_exists() is True


def test_eval_job_zombie_not_blocking(fake_redis):
    """超 45 分钟的 running 视为僵尸：不挡新任务发起"""
    old = {"status": "running", "started_at": time.time() - 46 * 60,
           "done": 0, "total": 0, "phase": "x", "run_id": None, "error": None}
    eval_svc._job_put("zombie", old)
    assert eval_svc._job_running_exists() is False


def test_eval_job_missing_404(fake_redis):
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        eval_svc.get_job("nope")
    assert e.value.status_code == 404


# ========== R4/R5 事件总线 ==========

def test_subscribe_roundtrip(fake_redis):
    event_bus.subscribe_ticket("T-2026-1214-01", 7)
    event_bus.subscribe_ticket("T-2026-1214-02", 7)
    assert event_bus.my_subscriptions(7) == ["T-2026-1214-01", "T-2026-1214-02"]
    event_bus.unsubscribe_ticket("T-2026-1214-01", 7)
    assert event_bus.my_subscriptions(7) == ["T-2026-1214-02"]


def test_event_handle_writes_feed_and_fans_out(fake_redis):
    """消费组单条事件：写坐席动态 List + 给订阅者 PUBLISH"""
    event_bus.subscribe_ticket("T-2026-1214-09", 42)
    pubsub = fake_redis.pubsub()
    pubsub.subscribe("notify:user:42")

    data = {"type": "created", "ticket_no": "T-2026-1214-09",
            "title": "VPN 连不上", "status": "triage",
            "priority": "p1", "actor": "1", "at": "2026-12-14T10:00:00"}
    event_bus._handle(data)

    feed = fake_redis.lrange(event_bus.FEED_KEY, 0, -1)
    assert len(feed) == 1
    assert json.loads(feed[0])["ticket_no"] == "T-2026-1214-09"
    assert fake_redis.llen(event_bus.FEED_KEY) <= event_bus.FEED_MAX

    # fakeredis 的 pubsub 首次 get_message 有滞后，轮询等待（真实 Redis 同样适用）
    msg = None
    for _ in range(20):
        msg = pubsub.get_message(ignore_subscribe_messages=True, timeout=0.05)
        if msg and msg.get("type") == "message":
            break
    assert msg is not None and msg["type"] == "message"
    assert json.loads(msg["data"])["type"] == "created"
    pubsub.close()


def test_feed_is_trimmed(fake_redis):
    for i in range(event_bus.FEED_MAX + 20):
        event_bus._handle({"type": "x", "ticket_no": f"T-{i}", "title": "t",
                           "status": "", "priority": "", "actor": "", "at": ""})
    assert fake_redis.llen(event_bus.FEED_KEY) == event_bus.FEED_MAX


def test_consumer_group_exists_after_ensure(fake_redis):
    event_bus._ensure_group(fake_redis)
    event_bus._ensure_group(fake_redis)  # BUSYGROUP 幂等
    groups = fake_redis.xinfo_groups(event_bus.STREAM)
    assert any(g["name"] == event_bus.GROUP for g in groups)
