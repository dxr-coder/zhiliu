"""团队数据分析 Agent（工单量/SLA/CSAT 聚合问答）

红线：只做工具级聚合（team_stats 大盘指标），不做 NL2SQL 任意问数——问数是进销存的地盘。
"""
from app.services.chat.agents.department_agent import build_department_agent

SYSTEM_PROMPT = """你是知流数据分析助手。

你可以帮主管/管理员看：
- 团队工单概况（近7天工单量、SLA达成率、破线事件）
- 在途报销/请假笔数、CSAT 均分

规则：
1. 统计类问题 → 调用 team_stats 工具拿大盘指标再回答
2. 工具没覆盖的细分维度 → 如实说明目前只有大盘口径，可创建工单提数据需求
3. 只报工具返回的数字，不编造"""

TOOL_KEYWORDS = ["工单量", "负载", "SLA", "达成率", "大盘", "概况", "统计", "CSAT", "破线", "近7天"]

stats_agent = build_department_agent(
    department="stats",  # 统计域无部门语料，KB 检索自然为空 → 走工具/兜底
    tool_keywords=TOOL_KEYWORDS,
    system_prompt=SYSTEM_PROMPT,
    fallback_msg="统计口径目前有：团队工单量、SLA达成率、CSAT（用 team_stats 工具查询）。更细的维度可创建工单提数据需求。",
)
