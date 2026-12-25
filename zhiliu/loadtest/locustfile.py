"""
Locust 压力测试脚本

功能：模拟用户对 SmartFlow 后端发压，测 QPS / P50/P95 延迟 / 错误率
用法：
  pip install locust
  locust -f loadtest/locustfile.py --host http://localhost:8000 --headless -u 20 -r 2 -t 90s --tags crud
  # -u=并发用户数  -r=每秒启动用户数  -t=持续时间  --tags=只跑带该 tag 的任务

场景设计（单 User 类，用 --tags 过滤任务）：
  crud        登录→会话列表/建会话/热榜/看板/健康（测 MySQL+Redis；写路径=POST /conversations）
  health      纯 /health 吞吐上限
  chat-mock   登录→同一批问题反复问（语义缓存命中主导，测编排链路开销）
  chat-real   登录→聊天（真实 LLM，低并发，测端到端延迟；需人工触发）

注意：
  - 工单/资产等业务在 Java（8081），本脚本只压 Python AI 栈（8000）
  - 测试账号 dxr 是 admin 角色，滑动窗口限流对 admin 不生效（UNLIMITED_ROLES）
  - 数据流：Locust 进程 → HTTP → uvicorn → FastAPI 路由 → MySQL/Redis/LLM
"""

import os
import random
import requests as _requests
from locust import HttpUser, task, between, tag


# ========== 测试账号（只用 dxr，其他账号不存在） ==========
CREDENTIALS = [
    {"username": "dxr", "password": "123456"},
]

# 共享 token：登录限流 5次/分钟/IP，20次/天/IP——压测统一用模块级预取的一个 token，
# 避免虚拟用户集体登录触发 429（JWT 无状态，多虚拟用户共用合法）
_SHARED = {"headers": {}}


def _preload_token():
    host = os.environ.get("LOCUST_HOST", "http://localhost:8000")
    try:
        resp = _requests.post(f"{host}/auth/login", json=CREDENTIALS[0], timeout=10)
        if resp.status_code == 200:
            token = resp.json().get("access_token", "")
            if token:
                _SHARED["headers"] = {"Authorization": f"Bearer {token}"}
    except Exception:
        pass  # 失败则 on_start 兜底重试


_preload_token()


CHAT_QUESTIONS = [
    "年假有多少天",
    "怎么申请报销",
    "会议室怎么预订",
    "wifi 密码是什么",
    "试用期多久转正",
    "差旅住宿标准是多少",
    "怎么开实习证明",
    "社保什么时候交",
]


class SmartFlowUser(HttpUser):
    """
    单 User 类：所有场景的任务都在这里，用 --tags 控制跑哪些。
    这样 Locust 只启动一个 User 类，不会出现"其他类被 tag 过滤后无任务"的报错。
    """

    wait_time = between(1, 3)

    def on_start(self):
        """共享 token 优先；预取失败时本用户兜底登录一次"""
        if _SHARED["headers"]:
            self.headers = _SHARED["headers"]
            return
        cred = random.choice(CREDENTIALS)
        resp = self.client.post("/auth/login", json=cred)
        if resp.status_code == 200:
            token = resp.json().get("access_token", "")
            self.headers = {"Authorization": f"Bearer {token}"}
        else:
            self.headers = {}

    # ---- 场景 1: CRUD 基础设施（全部是 Python 存活端点） ----

    @tag("crud")
    @task(3)
    def list_conversations(self):
        self.client.get("/conversations", headers=self.headers, name="/conversations [GET]")

    @tag("crud")
    @task(1)
    def create_conversation(self):
        # 写路径：query 参数接参
        title = f"压测会话-{random.randint(1000, 9999)}"
        self.client.post(f"/conversations?title={title}", headers=self.headers, name="/conversations [POST]")

    @tag("crud")
    @task(2)
    def hot_questions(self):
        self.client.get("/stats/hot-questions", headers=self.headers, name="/stats/hot-questions [GET]")

    @tag("crud")
    @task(1)
    def overview(self):
        self.client.get("/stats/overview", headers=self.headers, name="/stats/overview [GET]")

    @tag("crud")
    @task(1)
    def auth_me(self):
        self.client.get("/auth/me", headers=self.headers, name="/auth/me [GET]")

    @tag("crud", "health")
    @task(1)
    def health(self):
        self.client.get("/health", name="/health")

    # ---- 场景 2: Mock 聊天（语义缓存命中主导，测编排链路开销） ----

    @tag("chat-mock")
    @task(5)
    def chat_stream_mock(self):
        question = random.choice(CHAT_QUESTIONS)
        self.client.get(
            f"/chat/stream?message={question}",
            headers=self.headers,
            name="/chat/stream [mock]",
        )

    # ---- 场景 3: 真实聊天 ----

    @tag("chat-real")
    @task(5)
    def chat_stream_real(self):
        question = random.choice(CHAT_QUESTIONS)
        self.client.get(
            f"/chat/stream?message={question}",
            headers=self.headers,
            name="/chat/stream [real]",
        )
