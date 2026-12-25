"""统一 Redis 连接

功能：全 Python 侧共用一个连接（protocol=2 兼容 Redis 5——redis-py 8.x 默认发 HELLO，Redis5 不支持）。
数据流向：调用方 get_redis().<cmd> → localhost:6379；命令级异常由调用方 try/except fail-open。
数据形状：无（纯连接工厂）。
"""
import redis
from app.config import REDIS_HOST, REDIS_PORT, REDIS_DB, REDIS_PASSWORD

_conn: redis.Redis | None = None


def get_redis() -> redis.Redis:
    """共享连接（懒创建）。构造不联网，命令时才连——挂了由调用方 fail-open。"""
    global _conn
    if _conn is None:
        _conn = redis.Redis(
            host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB,
            password=REDIS_PASSWORD or None, decode_responses=True,
            protocol=2,
            socket_timeout=1,
            socket_connect_timeout=1,
        )
    return _conn
