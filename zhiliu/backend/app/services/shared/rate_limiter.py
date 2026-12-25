"""限流与配额服务

算法：滑动窗口（ZSet）——redis.io 四算法调研后的选择：
固定窗口 INCR 在临界点会放行 2 倍流量，滑动窗口按时间分数精确回看 window 秒，抗临界突发。
原子性：pipeline(transaction=True) = MULTI/EXEC，四步（清窗→记点→计数→续期）一次原子提交；
不用 Lua EVAL 是因为测试用的 fakeredis 无 lupa 不支持 eval（MULTI/EXEC 原生支持）。
数据形状：key=rate:{uid} / quota:{uid} / login:{ip}[:daily]，member=每次请求 uuid，score=时间戳。
"""
import time
import uuid

import redis
from app.config import REDIS_HOST, REDIS_PORT, REDIS_DB, REDIS_PASSWORD, RATE_LIMIT_PER_MINUTE, DAILY_QUOTA

# 短超时：Redis 挂了快速失败，避免拖死线程池（可用性 > 严格限流）
r = redis.Redis(
    host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB,
    password=REDIS_PASSWORD or None, decode_responses=True,
    protocol=2,
    socket_timeout=0.5,
    socket_connect_timeout=0.5,
)

UNLIMITED_ROLES = ("admin", "agent")  # 不限次数的角色

LOGIN_LIMIT_PER_MINUTE = 5  # 每 IP 每分钟最多登录尝试
LOGIN_DAILY_LIMIT = 20  # 每 IP 每天最多登录尝试


def _sliding_window(key: str, window_sec: int, limit: int) -> tuple[bool, int]:
    """滑动窗口计数：返回 (是否放行, 窗口内次数)。调用方保证 Redis 可用（异常上抛 fail-open）。"""
    now = time.time()
    member = uuid.uuid4().hex
    pipe = r.pipeline(transaction=True)  # MULTI/EXEC 原子提交
    pipe.zremrangebyscore(key, "-inf", now - window_sec)  # ① 清掉窗外的点
    pipe.zadd(key, {member: now})                          # ② 记本次请求
    pipe.zcard(key)                                        # ③ 窗内计数
    pipe.expire(key, window_sec + 1)                       # ④ 续期（最后一个点过期后键自毁）
    results = pipe.execute()
    count = int(results[2])
    return count <= limit, count


def check_rate_limit(user_id: int, role: str) -> dict:
    """
        检查用户是否超过限流/配额。

        返回：
            {"allowed": True, "remaining": 8}   → 正常，剩余8次
            {"allowed": False, "remaining": 0}  → 超限
    """
    # admin / customer_service 完全不限流
    if role in UNLIMITED_ROLES:
        return {"allowed": True, "remaining": 999}

    try:
        return _rate_limit_inner(user_id, role)
    except Exception:
        # Redis 故障 fail-open，不挡业务
        return {"allowed": True, "remaining": 999, "fail_open": True}


def _rate_limit_inner(user_id: int, role: str) -> dict:
    # 1. 分钟滑动窗口（60s 回看）
    minute_ok, minute_count = _sliding_window(f"rate:{user_id}", 60, RATE_LIMIT_PER_MINUTE)
    if not minute_ok:
        return {"allowed": False, "remaining": 0, "reason": "minute"}

    # 2. 日滑动窗口（24h 回看）
    day_ok, day_count = _sliding_window(f"quota:{user_id}", 86400, DAILY_QUOTA)
    if not day_ok:
        return {"allowed": False, "remaining": 0, "reason": "daily"}

    remaining = min(
        RATE_LIMIT_PER_MINUTE - minute_count,
        DAILY_QUOTA - day_count,
    )
    return {"allowed": True, "remaining": max(remaining, 0)}


def check_login_rate_limit(ip: str) -> tuple[bool, str]:
    """
    登录/注册 IP 限流：防撞库暴破（滑动窗口，临界点不放行双倍流量）。
    返回 (是否拦截, 提示语)。
    """
    try:
        return _login_rate_inner(ip)
    except Exception:
        return False, ""  # fail-open：Redis 挂了不拦登录


def _login_rate_inner(ip: str) -> tuple:
    minute_ok, _ = _sliding_window(f"login:{ip}", 60, LOGIN_LIMIT_PER_MINUTE)
    if not minute_ok:
        return True, "登录过于频繁，请稍后再试"
    day_ok, _ = _sliding_window(f"login:{ip}:daily", 86400, LOGIN_DAILY_LIMIT)
    if not day_ok:
        return True, "今日登录次数已达上限，请明天再试"
    return False, ""
