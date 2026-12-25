"""热门问题榜（ZSet）

功能：员工问过的问题 ZINCRBY 累计热度，供首页「大家都在问」与运营分析。
数据流向：chat 回答完成 → hit(question) → Redis ZSet hot:questions；前端 → GET /stats/hot-questions → top(n)
数据形状：member=归一化问题（去空白/截断80字），score=热度分；Redis 挂了静默降级（榜是旁路功能）。
出处：黑马点评销量热榜 ZSet 平移（服务台化：商品榜→高频问题榜）。
"""
from app.services.shared.redis_client import get_redis

HOT_KEY = "hot:questions"
_TTL_DAYS = 7


def _normalize(question: str) -> str:
    q = " ".join((question or "").split())
    return q[:80]


def hit(question: str) -> None:
    """一次问答 +1 热度（fail-open：Redis 挂了不影响回答主流程）。"""
    member = _normalize(question)
    if not member:
        return
    try:
        r = get_redis()
        pipe = r.pipeline(transaction=True)
        pipe.zincrby(HOT_KEY, 1, member)
        pipe.expire(HOT_KEY, _TTL_DAYS * 86400)
        pipe.execute()
    except Exception:
        pass


def top(n: int = 10) -> list[dict]:
    """热度前 n（分高在前）；Redis 不可用返回空列表。"""
    try:
        rows = get_redis().zrevrange(HOT_KEY, 0, max(n - 1, 0), withscores=True)
        return [{"question": m, "score": int(s)} for m, s in rows]
    except Exception:
        return []
