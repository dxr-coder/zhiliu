# SmartFlow 压力测试报告

## 测试环境

- **后端**：uvicorn 单进程，localhost:8000
- **数据库**：MySQL 8.0（连接池 maxconnections=20）
- **缓存**：Redis 7（AOF 持久化）
- **向量库**：Milvus Lite（var/milvus/zhiliu_rag.db，jieba BM25 + bge-m3 dense）
- **压测工具**：Locust（单进程 gevent 模式）
- **测试账号**：dxr（admin 角色，限流白名单 UNLIMITED_ROLES）

## 场景设计

| 场景 | tag | 并发 | 时长 | 测什么 |
|------|-----|------|------|--------|
| CRUD 基础设施 | `crud` | 20 | 90s | MySQL+Redis 读写性能（Python 存活端点） |
| Mock 聊天 | `chat-mock` | 10 | 60s | 语义缓存命中路径 + 编排链路开销 |
| 真实聊天 | `chat-real` | 3 | 1min | 端到端延迟（受 LLM API 限制，需人工触发） |
| 健康检查 | `health` | 50 | 60s | 最轻量端点吞吐上限 |

> **2026-12-15 复测说明**：工单/资产路由已迁 Java（B9 下线），locustfile 的 crud 场景
> 换成 Python 存活端点（/conversations、/stats/*、/auth/me、/health）。
> 登录限流 5/min/IP → 脚本改为**模块级预取一个共享 token**（JWT 无状态，多虚拟用户共用合法）。
> 原始 CSV：`loadtest/results/{health,crud,chat-mock}_stats.csv`。

## 2026-12-15 复测结果（当前端点）

### health（50 并发，60s）

| 指标 | 值 |
|------|-----|
| GET /health 请求数 | 1393（0 失败） |
| 吞吐 | **23.5 req/s**（受 locust wait_time 1-3s 限制，非容量上限） |
| P50 / P95 / P99 | **3ms / 6ms / 13ms** |
| POST /auth/login（on_start） | P50≈2.0s，bcrypt cost=12 设计使然；50 用户齐登触发 5/min/IP 登录限流 429（已用共享 token 方案规避） |

### CRUD（20 并发，90s，868 请求 0 失败）

| 接口 | 请求数 | P50 | P95 | 说明 |
|------|--------|-----|-----|------|
| GET /conversations | 304 | 10ms | 15ms | MySQL 会话列表读 |
| POST /conversations | 98 | 10ms | 15ms | 写路径（query 接参） |
| GET /stats/hot-questions | 165 | 7ms | 11ms | Redis ZSet 读 |
| GET /stats/overview | 114 | 10ms | 19ms | 聚合查询（最重读） |
| GET /auth/me | 102 | 7ms | 11ms | JWT 解析 + 角色查询 |
| GET /health | 85 | 3ms | 6ms | 极轻量 |

- 聚合：P50=9ms / P95=14ms / 0% 失败
- **~1% 尾延迟 ≈2s**：各接口 P99 都落在 ~2000ms（疑 uvicorn keep-alive/GC 毛刺），P98 及以下全部 <20ms
- 登录延迟 2.0-2.3s：bcrypt cost=12 安全设计，不是性能问题

### chat-mock（10 并发，60s，缓存已预热）

| 指标 | 值 |
|------|-----|
| 请求数 | 282（0 失败） |
| P50 / P95 / P99 | **10ms / 20ms / 2100ms** |
| 吞吐 | 4.7 req/s（wait_time 1-3s 限制） |

**冷热对比**（首次未预热跑，36 请求）：缓存命中 P50=13ms，**未命中走完整评分链路 26-77s**
（查询改写 → grade_documents → 生成 → 幻觉评级 → 答案评级，4-5 次串行 LLM 调用）。
结论：**稳态延迟由缓存命中主导（10ms 级），单次未命中的成本由 LLM API 串行调用决定**——
这正是「缓存优先 + 评分闭环」架构的预期形态。

### 压测结论（2026-12-15）

1. 本地基础设施（MySQL+Redis+JWT）在 20-50 并发下毫无压力，P95 ≤ 20ms
2. 聊天链路稳态（缓存命中）P50=10ms；未命中成本 26-77s 全在外部 LLM API
3. 尾延迟 ~2s（~1%）值得后续观察，不影响 P95
4. 登录限流 5/min/IP 对压测是硬约束——脚本已改共享 token，这也是限流生效的旁证

---

## 历史报告（2026 初测，端点已迁 Java 的部分仅存档）

### CRUD 场景结果（20 并发，2 分钟）

### 延迟分布

| 接口 | 请求数 | P50 | P95 | P99 | 说明 |
|------|--------|-----|-----|-----|------|
| GET /health | 154 | 2ms | 4ms | 6ms | 极轻量，无压力 |
| GET /tickets | 499 | 9ms | 15ms | 35ms | MySQL 读稳定 |
| GET /stats | 324 | 6ms | 10ms | 25ms | 聚合查询快 |
| POST /tickets | 168 | 8ms | 13ms | 56ms | 写入也快 |
| POST /auth/login | 20 | 2200ms | 2300ms | 2300ms | bcrypt 故意慢 |

### 吞吐量

- **聚合 RPS**：~10（20 并发下）
- **失败率**：0%（1165 请求全部成功）
- **登录延迟 2.2s 的原因**：bcrypt cost=12 是安全设计选择（防止彩虹表攻击），不是性能问题

### 结论

20 并发下 MySQL+Redis 完全没有压力，所有接口 P95 < 15ms。连接池 maxconnections=20 在此并发下够用。

## chat-mock 场景结果（10 并发，2 分钟）

### GPU vs CPU 对比

embedding（bge-small-zh，历史对比；现行 bge-m3）+ reranker（bge-reranker）两个本地模型，从 CPU 迁移到 RTX 3050 GPU 后的对比：

| 指标 | CPU 基线 | GPU | 提升 |
|------|---------|-----|------|
| 完成请求数 | 3 | 72 | **24 倍** |
| P50 | 25,000ms | **7ms** | 缓存命中几乎瞬时 |
| P75 | 105,000ms | 15ms | |
| P90 | — | 44,000ms | 首次未命中请求 |
| P95 | — | 57,000ms | |
| 失败率 | 0% | 0% | |

### 结果解读

- **P50=7ms**：大部分请求命中语义缓存，直接返回，不走模型推理
- **P90+ 首次请求慢**：未命中缓存的请求走完整链路（查询改写 LLM API → 检索 → 生成 LLM API），瓶颈从 CPU 推理转移到 **LLM API 网络延迟**
- 模型推理本身（embedding + rerank）在 GPU 上已不是瓶颈

### GPU 迁移改动

两个文件各加一行 `DEVICE` 常量，自动检测 CUDA，无卡回退 CPU：

- `app/services/embedding.py`：`SentenceTransformer(EMBEDDING_MODEL, device=DEVICE)`
- `app/services/reranker.py`：`CrossEncoder(MODEL_NAME, device=DEVICE)`

### 压测结论

GPU 把推理瓶颈消掉后，压测显示剩余延迟主要来自外部 LLM API 调用（不可控），本地基础设施（检索+精排+缓存）已不是瓶颈。这正是压测分场景设计的意义——CRUD 测基础设施，chat-mock 测编排链路，chat-real 测端到端。

## 已知限制与瓶颈

### 1. 单进程瓶颈
uvicorn 默认 1 worker，Locust 并发再高也会被单进程 GIL 限制。要测多 worker 需 `uvicorn --workers 4`，但内存 job 表会不一致（已知取舍）。

### 2. LLM API 延迟不可控
chat-real 场景每次调用 5-20s，受外部 API 限制，本地压测无法优化。生产环境需要考虑请求队列和超时熔断。

### 3. bcrypt 登录延迟
登录接口 P50=2.2s 是 bcrypt cost=12 的设计选择。如果要优化：降低 cost（牺牲安全性）或改用 argon2（可调参数更灵活）。

### 4. 无独立检索端点
检索只在 chat 流程里（hybrid_search 不是独立 HTTP 接口），所以没有单独的 retrieval 场景。chat-mock 间接覆盖了检索链路。

## 如何复现

```bash
# 1. 启动后端
cd zhiliu
uvicorn app.main:app --port 8000

# 2. 运行压测（另一个终端）
cd ..
pip install locust

# CRUD 场景
locust -f locust/locustfile.py --host http://localhost:8000 \
  --headless -u 20 -r 2 -t 2m --tags crud

# Mock 聊天场景
locust -f locust/locustfile.py --host http://localhost:8000 \
  --headless -u 10 -r 2 -t 2m --tags chat-mock

# 健康检查场景
locust -f locust/locustfile.py --host http://localhost:8000 \
  --headless -u 50 -r 5 -t 1m --tags health
```

### 生成 HTML 报告

```bash
locust -f locust/locustfile.py --host http://localhost:8000 \
  --headless -u 20 -r 2 -t 2m --tags crud \
  --html=locust/report-crud.html
```

## 指标解读

- **RPS**（Requests Per Second）：每秒处理请求数
- **P50**：50% 的请求比这个值快（中位数）
- **P95**：95% 的请求比这个值快（长尾延迟）
- **P99**：99% 的请求比这个值快（极端长尾）
- **失败率**：错误请求占比（4xx/5xx）

**生产基线参考**：P50 < 50ms，P95 < 200ms，失败率 < 0.1% 是健康状态。
