# 知流 · Web 前端

> 功能：Vue 3 SPA（对话 / 工作台 / 管理端），对接 Java 业务（8081）与 Python AI（8000）
> 数据流向：页面 → `api/java.js`（java_token，业务）或 `api/index.js`（Python token，AI/知识）
> 数据形状：Java 统一 `Result{code,msg,data}`；AI 侧 `{access_token,…}`；聊天为 SSE JSONL（meta/token/correction/done）

## 怎么打开

```bash
cd D:\pythondata\mianshi\03-projects\zhiliu\web
npm install
npm run dev        # http://localhost:5173（/api→8081，/auth /stats /chat 等→8000）
npm run test       # vitest：3 文件 / 15 用例
npm run build      # 产物 dist/
```

## 页面地图

| 路由 | 页面 | 说明 |
|---|---|---|
| /login | 登录 | Java 为身份源，静默补 Python AI 会话 |
| /chat | 对话 | SSE JSONL 流式、热榜「大家都在问」、A/B chip |
| /office | 工作台 | 员工端/主管端/管理端三视图；请假报销工单会议室资产采购 + 服务目录/访客/值班/变更/问题/盘点/通知 |
| /tickets/:id | 工单详情 | 状态机按钮白名单、SLA 倒计时、事件时间线、CSAT 评分 |
| /admin/* | 管理端 | 概览/用户/知识库/审计/链路监控/AB/评测/配置（AdminLayout） |

## 关键机制

- **双 token**：`java_token`（业务唯一身份源）与 Python `token`（AI 会话）隔离；401 各自清各自
- **admin 守卫**：路由 beforeEach 读 Python `role_name` 或 `java_user.roles` 含 admin
- **实时通知**：`composables/useNotifyStream.js` fetch SSE（pubsub fan-out），toast + 30s 轮询未读互补
- **聊天流**：`composables/useChatStream.js` 解析 JSONL 行协议
- **无状态库**：不引 Pinia，全部组合式函数 + 模块缓存

## 测试

```bash
npm run test   # vitest run
```

覆盖：路由收口与 admin 守卫 · java_token 存取 · Office/Config/Login 关键不变量。

## 冒烟/E2E 脚本

- `scripts/smoke-frontend.mjs` — Playwright 页面冒烟（登录→工作台 7 Tab→工单详情→链路监控，12 断言）
- `scripts/e2e-approval.mjs` — 审批流 E2E（真后端）
