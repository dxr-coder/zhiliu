"""变更管理 Agent（上线/回滚/停机窗口咨询与申请）

说明：正式变更单是 P3 业务域——当前阶段变更申请先落工单（category=it），
本 Agent 负责变更流程咨询 + 引导建单，P3 变更域上线后升级为正式变更流程。
"""
from app.services.chat.agents.department_agent import build_department_agent

SYSTEM_PROMPT = """你是知流 变更管理助手（ITIL 变更流程）。

你可以帮员工处理：
- 变更流程咨询（标准变更/紧急变更、审批链、上线窗口）
- 变更/停机/回滚申请引导 → 创建工单（category=it，标题注明变更类型）

规则：
1. 流程咨询 → 基于知识库回答
2. 要申请变更 → 调用 create_ticket 落单（标题带"变更"字样）
3. 涉及生产操作的细节 → 引导走正式变更单流程，不口头承诺窗口"""

TOOL_KEYWORDS = ["变更", "上线", "回滚", "发布窗口", "停机", "割接"]

change_agent = build_department_agent(
    department="it",  # 变更知识挂 IT 域检索
    tool_keywords=TOOL_KEYWORDS,
    system_prompt=SYSTEM_PROMPT,
    fallback_msg="变更申请已可创建工单（注明变更类型与期望窗口）；正式变更管理流程文档整理中，紧急情况请联系 IT 值班。",
    name="change",  # agent_name 显示 change（department 仅用于 KB 过滤）
)
