<div align="center">

# 知流 · 智能 IT 服务管理平台

**企业内部智能服务台 · RAG 知识库 · 多 Agent 编排 · 全链路可观测**

*请假 / 报销 / 工单 / 会议室 / 资产全在这办，制度问题问 AI 秒回，IT 故障按 SLA 自动升级*

![Java](https://img.shields.io/badge/Java-21-orange)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.2-green)
![Python](https://img.shields.io/badge/Python-3.11-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.156-teal)
![Vue3](https://img.shields.io/badge/Vue3-3.4-brightgreen)
![Milvus](https://img.shields.io/badge/Milvus-Lite-purple)
![LangGraph](https://img.shields.io/badge/LangGraph-0.2-red)

</div>

---

## 一句话

> Java 管业务，Python 管 AI，前端三端分离，全流程可追溯。AI 写业务只经统一出口，保证权限与审计收口。

---

## 架构

```
┌─────────────────────────────────────────────────────────────────┐
│                        浏览器 Vue3 :5173                         │
│              双 Token：java_token(业务) + token(AI)              │
└──────────────────────────┬──────────────────────────────────────┘
                           │
          ┌────────────────┼────────────────┐
          ▼                                 ▼
┌─────────────────────┐           ┌─────────────────────┐
│  Java Spring Boot   │           │  Python FastAPI     │
│      :8081          │           │      :8000          │
│                     │           │                     │
│  工单状态机(12态)    │           │  RAG 双路检索        │
│  SLA 自动升级       │  java_    │  多 Agent 编排       │
│  审批链(会签/或签)   │◄──bridge──┤  评分闭环防幻觉       │
│  请假台账           │  (JWT)    │  SSE 实时推送        │
│  会议室/资产        │           │  评测体系            │
│                     │           │                     │
│  MyBatis-Plus       │           │  Milvus Lite        │
│  MySQL(sf_* 37表)   │           │  LangGraph          │
│  Redis(锁/发号/Stream)│          │  Redis(限流/热榜)    │
└─────────────────────┘           └──────────┬──────────┘
                                             │
                                             ▼
                                   ┌─────────────────┐
                                   │   MiMo API      │
                                   │   (大模型)       │
                                   └─────────────────┘
```

| 模块 | 技术栈 | 端口 | 职责 |
|:---:|:---|:---:|:---|
| **server** | Java 21 · Spring Boot 3 · MyBatis-Plus | 8081 | 工单/审批/请假/会议室/资产等 7 个业务域 |
| **backend** | Python · FastAPI · LangGraph · Milvus Lite | 8000 | RAG 检索、多 Agent 编排、评测、SSE |
| **web** | Vue3 · Vite · Tailwind CSS | 5173 | 对话页、工作台、管理端 |
| **deploy** | Docker Compose · K8s | — | 容器化部署 |

---

## 核心能力

<table>
<tr>
<td width="50%">

### RAG 知识库

- **双路混合检索** — jieba BM25 + bge-m3 向量
- **RRF 融合 + bge-reranker 精排** — k=100，多问法取 max
- **450/80 切块** — 适配精排 512 token 窗口
- **评分闭环防幻觉** — 相关评→改写→生成→幻觉评→答非所问
- **句级溯源** — 每句标注来源，独立字段不污染正文

</td>
<td width="50%">

### 多 Agent 编排

- **LangGraph 状态机** — 情感→知识库先行→意图路由
- **10 个业务 Agent** — HR/IT/财务/FAQ/资产/统计/变更
- **16 个业务工具** — 查询类准确率 **91%（52/57）**
- **Function Calling** — 工具调用过程可视化

</td>
</tr>
<tr>
<td width="50%">

### 工单系统

- **十二态状态机** — 非法迁移 409 拒绝
- **SLA 自动升级** — 每分钟扫描，超时自动升级+通知
- **审批链** — 会签/或签/驳回重提，金额阈值强制拦截
- **事件驱动** — Redis Stream→SSE 实时推送

</td>
<td width="50%">

### 安全与稳定

- **JWT 双 Token** — access + refresh 轮换 + 复用检测
- **分布式锁** — SET NX + Lua 原子解锁，锁包裹事务
- **滑动窗口限流** — ZSet 60s 回看，admin 白名单
- **模型三档路由** — fast/smart/backup + 熔断降级

</td>
</tr>
</table>

---

## 评测终分

<div align="center">

| 层级 | 指标 | 结果 |
|:---:|:---|:---:|
| **语料** | 60 篇 · 4 格式 · avg 4647 字 · 801 切片 | — |
| **金标** | 242 题（222 可答 + 20 拒答）· GT 逐字对齐 | **100%** |
| **检索** | Recall@5 | **0.969** |
| | Hit@1 | **0.857** |
| **生成** | faithfulness | **0.987** |
| | 正确拒答率 | **0.947**（20 负例拒对 19） |
| **离线** | RAGAS 四分 | faithfulness / answer_relevancy / context_precision / answer_correctness |
| **工具** | 查询类准确率 | **91%（52/57）** |
| **测试** | pytest + mvn + vitest | **90 + 61 + 15** 全绿 |
| **压测** | health P95 / crud 868req | **6ms / 0 失败** |

</div>

---

## 快速启动

### 环境要求

| 依赖 | 版本 |
|:---|:---|
| Java | 21+ |
| Maven | 3.9+ |
| Python | 3.11+ |
| MySQL | 8.0+ |
| Redis | 5.0+（D:\Redis5） |
| Node | 18+ |

### 1 · 启动 Java 后端

```bash
cd server
mvn install -DskipTests
cd smartflow-server
mvn spring-boot:run
# ✅ 端口 8081
```

### 2 · 启动 Python AI

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --port 8000
# ✅ 端口 8000
```

### 3 · 启动前端

```bash
cd web
npm install
npm run dev
# ✅ 端口 5173
```

### 4 · 访问

| 入口 | 地址 |
|:---|:---|
| 前端 | http://localhost:5173 |
| 管理员 | `dxr / 123456` |
| 普通员工 | `testuser / 123456` |

---

## 目录结构

```
zhiliu/
├── server/                      # Java 业务后端
│   ├── smartflow-server/        # 主模块（Controller/Service/Mapper）
│   ├── smartflow-pojo/          # 实体类（37 张表）
│   └── sql/                     # 建表脚本
├── backend/                     # Python AI 服务
│   ├── app/
│   │   ├── routes/              # API 路由
│   │   ├── services/
│   │   │   ├── rag/             # RAG 检索（Milvus/RRF/精排）
│   │   │   ├── chat/            # 对话/Agent/LangGraph
│   │   │   ├── quality/         # 评测体系
│   │   │   └── shared/          # 缓存/限流
│   │   └── middleware.py        # TraceMiddleware
│   └── scripts/                 # 评测/语料脚本
├── web/                         # Vue3 前端
│   └── src/
│       ├── views/               # 13 个页面
│       └── composables/         # useChatStream / useNotifyStream
├── deploy/                      # Docker / K8s 部署
└── docs/                        # 文档
```

---

## 测试

```bash
# Python（90 个用例，零外部依赖）
cd backend && python -m pytest tests/ -q

# Java（61 个用例）
cd server && mvn test

# 前端（15 个用例）
cd web && npx vitest run
```

---

<div align="center">

**License** MIT

</div>
