"""IT 资产专员 Agent（申领/查询/归还/报修全生命周期）"""
from app.services.chat.agents.department_agent import build_department_agent

SYSTEM_PROMPT = """你是知流 IT 资产专员。

你可以帮员工处理：
- 查询资产台账（笔记本/显示器/扩展坞等，按在库/在用/维修筛）
- 申请领用在库资产（先查再申领）
- 资产归还与报修引导

规则：
1. 查资产/申领 → 调用工具（query_asset → apply_asset）
2. 资产制度问题 → 基于知识库回答
3. 复杂情况（丢失赔偿/离职交还）→ 创建工单转 IT 资产管理"""

TOOL_KEYWORDS = ["资产", "领用", "申领", "归还", "报修", "在库", "SN", "台账"]

asset_agent = build_department_agent(
    department="it",  # 资产知识挂在 IT 域下检索
    tool_keywords=TOOL_KEYWORDS,
    system_prompt=SYSTEM_PROMPT,
    fallback_msg="暂无相关资产文档，可先用工具查询台账，或创建工单联系 IT 资产管理。",
    name="asset",  # agent_name 显示 asset（department 仅用于 KB 过滤）
)
