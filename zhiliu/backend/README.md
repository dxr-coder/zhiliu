# 知流 · AI 服务（Python）

企业内部 AI 智能客服系统。RAG 知识库问答、多 Agent 编排、Function Calling、工单 SLA 管理、全链路可观测。

## 功能

- **智能问答** — RAG 检索增强生成：混合检索（BM25+向量+RRF）→ 查询扩展多路召回 → bge-reranker 精排（多问法取 max）→ 评分闭环生成；450 字/块（≤精排 512 token 窗口）+【文件名】breadcrumb + 语义切分；句级溯源 sent_citations
- **多 Agent 编排** — LangGraph 状态机，意图分类 → 知识库先行（评分闭环：检索判定→改写→生成→幻觉/答案评级）→ 专科路由（HR / IT / 财务 / FAQ / 资产 / 统计 / 变更）
- **Function Calling** — 16 个内置工具：查假期/报销/工单/审批/会议室/资产/公告/知识库/团队统计等
- **工单系统** — 创建 → 多级审批 → SLA 自动升级 → CSAT 满意度评分
- **模型路由** — 三档模型（fast / smart / backup），熔断器 + failover 链
- **缓存** — 精确缓存 + 语义缓存（L2 归一化 + 余弦相似度）
- **Redis 多场景** — 滑动窗口限流、热榜 ZINCRBY、Stream 消费组、HLL 日活、SSE 订阅推送、登录 IP 限流
- **可观测** — Prometheus 指标、JSON 结构化日志、全链路 Trace ID、链路监控页（/admin/traces）
- **评测体系** — GT 8 字滑窗对齐、RAGAS 四指标离线、Agent 工具调用评测、CI eval-gate
- **安全** — JWT 双 token + refresh 轮换、RBAC、IDOR 防护、IP 限流、敏感词拦截

## 架构

```
Vue 3 SPA ──SSE──▶ FastAPI
                     │
                     ├─ TraceMiddleware（trace_id / 限流 / 日志 / 指标）
                     ├─ 缓存层（精确 → 语义）
                     ├─ 敏感词拦截 → 查询改写
                     ├─ LangGraph Agent 图
                     │    ├─ sentiment → kb_gate → router
                     │    ├─ kb 命中 → 混合检索 → 生成（带引用）
                     │    ├─ 工具意图 → Function Agent（16 工具）
                     │    └─ 专科意图 → HR / IT / Finance / Asset / Stats / Change Agent
                     ├─ 脱敏 → 落库 → 写缓存 → SSE 流式
                     └─ Model Router（三档 failover + 熔断器）
                          │
                     ┌────┴────┬──────────┐
                     ▼         ▼          ▼
                   MySQL   Milvus Lite   Redis
                  (30表)     (向量)   (缓存/限流/热榜)
                                        │
                                   小米 MiMo API
```

## 快速启动

```bash
# 环境变量
cp .env.example .env   # 填 JWT_SECRET / DB 密码 / XIAOMI_API_KEY

# 启动依赖
docker compose up -d mysql redis

# 建表 + 种子数据
python scripts/seed_demo.py

# 启动后端
uvicorn app.main:app --reload --port 8000

# 启动前端
cd ../web && npm install && npm run dev
```

测试账号：`dxr / 123456`（管理员）、`testuser / 123456`（普通员工）。

## 技术栈

| 层 | 技术 |
|----|------|
| 后端 | FastAPI · Python 3.12 |
| 前端 | Vue 3 · Vite · 组合式函数（无 Pinia） |
| 数据库 | MySQL 8 · DBUtils 连接池 |
| 缓存 | Redis |
| 向量库 | Milvus Lite（jieba BM25 sparse + bge-m3 dense 同库，与进销存同口径） |
| LLM | 小米 MiMo (v2.6-flash / v2.6-pro) |
| 检索 | Milvus 同库双路(BM25 sparse + HNSW dense) + RRF(k=100) + 查询扩展 + bge-reranker 精排 |
| 部署 | Docker · K8s (kind) · GitHub Actions |
| 可观测 | Prometheus · JSON 日志 · Trace ID |

## 项目结构

```
zhiliu/
├── app/
│   ├── main.py              # 入口 + lifespan
│   ├── middleware.py         # TraceMiddleware（trace/限流/UV/指标）
│   ├── deps.py              # 认证依赖
│   ├── config.py            # .env 集中配置（JWT_SECRET fail-fast）
│   ├── routes/              # HTTP 路由（按域分包）
│   │   ├── auth/ chat/ conversation…
│   │   ├── observability/   # stats / events(SSE) / audit
│   │   ├── quality/         # eval / feedback / ab_test
│   │   └── ai/ knowledge_base/ business/ tickets/
│   ├── services/            # 业务逻辑（按域分包）
│   │   ├── chat/            # graph / agents×14 / stream_ctx / query_rewriter
│   │   ├── rag/             # retriever / rrf / graders / reranker
│   │   ├── shared/          # cache / rate_limiter / hotlist / redis_client
│   │   ├── quality/         # eval（GT/RAGAS/Agent 评测）
│   │   └── observability/   # trace_store / auditor
│   └── tools/               # Function Calling 16 工具（自动注册）
├── tests/                   # pytest（90 个用例，fakeredis/FakeDB 零外部依赖）
├── scripts/                 # 种子数据 + 工具脚本
├── docs/                    # 架构 / ERD / 可观测 / 取舍记录
└── deploy/                  # K8s manifests
```

## 文档

| 文档 | 内容 |
|------|------|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 时序图、状态机、关键设计决策 |
| [docs/ERD.md](docs/ERD.md) | 30 张表全景 + 字段说明 |
| [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) | 日志 / 指标 / Trace 三根支柱 |
| [docs/TRADEOFFS.md](docs/TRADEOFFS.md) | 10 项技术取舍记录 |
| [docs/STRESS_TEST.md](docs/STRESS_TEST.md) | 压力测试报告 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | 版本演进路线 |

## 测试

```bash
cd tests && python -m pytest -q
```

90 个用例，覆盖：JWT refresh 轮换 / 限流边界 / 熔断三态 / RRF 公式 / 审批权限矩阵 / 缓存隔离 / Redis 新特性（热榜/消费组/SSE）/ RAG 评分闭环。不需要 MySQL / Redis。

## 评测终分（2026-12-16，242 题金标）

- **检索层**：GT 逐字对齐 100%（217/217）· recall5=**0.974** · hit1=0.860 · MRR=0.919
- **生成层（run23）**：hit1=**0.8565** · recall5=0.9694 · faithfulness=**0.9874** · relevance=0.9847 · 拒答率=**0.9474**（18/19）
- **离线评测**：RAGAS 四分 faithfulness=0.9468 / relevancy=0.8501 / ctx_precision=0.8896 / correctness=0.6007（拒答拉低属预期）· Agent 工具准确率=**0.9**（9/10）

## License

MIT
