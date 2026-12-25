# SmartFlow 压力测试（Locust）

## 快速开始

```bash
# 安装 Locust（任一环境均可；本机 mianshi conda 环境已带 2.46.x）
pip install locust

# 启动后端（另一个终端）
cd zhiliu/backend
uvicorn app.main:app --port 8000

# 跑压测（场景 1：CRUD 基础设施）
locust -f loadtest/locustfile.py --host http://localhost:8000 --headless -u 20 -r 4 -t 90s --tags crud

# 跑压测（场景 2：聊天缓存命中路径）
locust -f loadtest/locustfile.py --host http://localhost:8000 --headless -u 10 -r 2 -t 60s --tags chat-mock

# 跑压测（场景 3：健康检查吞吐）
locust -f loadtest/locustfile.py --host http://localhost:8000 --headless -u 50 -r 10 -t 60s --tags health
```

## 4 个场景说明

| 场景 | tag | 并发建议 | 时长 | 测什么 | 预期瓶颈 |
|------|-----|---------|------|--------|---------|
| CRUD | `crud` | 20-50 | 90s | MySQL+Redis 基础设施（/conversations /stats /auth/me） | 连接池（maxconnections=20） |
| Mock 聊天 | `chat-mock` | 10-20 | 60s | 缓存命中路径 + 编排开销 | 基本无（P50≈10ms） |
| 真实聊天 | `chat-real` | 3-5 | 1min | 端到端延迟 | LLM API 延迟（未命中 26-77s/次） |
| 健康检查 | `health` | 50-100 | 60s | 最轻量端点吞吐上限 | uvicorn 单进程 |

## 关键机制（改脚本前必读）

1. **共享 token**：登录限流 5 次/分钟/IP、20 次/天/IP。脚本在**模块加载时预取一个 dxr token**
   给全部虚拟用户共用（JWT 无状态，合法）。若预取失败会逐用户兜底登录——并发一高必 429。
2. **跑前清登录计数**（否则当天额度耗尽）：
   ```bash
   python -c "import redis;r=redis.Redis(host='127.0.0.1',port=6379,db=0,protocol=2);[r.delete(k) for k in r.scan_iter('login:*')]"
   ```
3. **chat-mock 想要命中**：先用**正确 UTF-8**（Python requests，别用 Git Bash curl 传中文——
   会把问题编成乱码 key）把 8 个固定问题各问一遍预热。
4. **只压 Python（8000）**：工单/资产等业务在 Java（8081），本脚本不含 Java 场景。

## 结果怎么看

Locust 输出关键指标：
- **RPS**（Requests Per Second）：每秒处理请求数
- **P50/P95/P99**：50%/95%/99% 的请求延迟（P95 = 95% 的请求比这个值快）
- **失败率**：错误请求占比

HTML 报告（可选）：
```bash
locust -f loadtest/locustfile.py --host http://localhost:8000 \
  --headless -u 20 -r 4 -t 90s --tags crud \
  --csv=loadtest/results/crud --html=loadtest/results/crud.html
```

**最新数字**见 `backend/docs/STRESS_TEST.md`（2026-12-15 复测：health P95=6ms、CRUD P95=14ms、chat-mock 命中 P50=10ms）。

## 已知限制

1. **无独立检索端点**：检索只在 chat 流程里，chat-mock 间接覆盖检索链路。
2. **chat-real 必须 ≤5 并发**：未命中缓存走完整评分链路（4-5 次串行 LLM 调用，26-77s），高并发会打爆 API 配额。
3. **单进程瓶颈**：uvicorn 默认 1 worker，Locust 并发再高也会被单进程 GIL 限制。要测多 worker 需 `uvicorn --workers 4`，但内存 job 表会不一致（已知取舍）。
4. **~1% 尾延迟 ≈2s**：各场景 P99 都见 ~2s 毛刺（疑 keep-alive/GC），P98 及以下 <20ms，暂未归因。
