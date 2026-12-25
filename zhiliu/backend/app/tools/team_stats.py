"""团队工单与SLA概况工具"""

SCHEMA = {
    "description": "【查询】查询团队工单概况：近7天工单量、SLA达成率、在途报销等大盘指标",
    "parameters": {"type": "object", "properties": {}, "required": []}
}

def execute(request=None) -> dict:
    from app.services.bridge.java_bridge import _call_as_user
    result = _call_as_user(request, "GET", "/stats/dashboard")
    if result.get("error"):
        return {"error": result["error"]}
    # Java 返回嵌套结构：business.*（业务大盘）+ ops.*（运维/AI）
    data = result.get("data") or {}
    biz = data.get("business") or {}
    ops = data.get("ops") or {}
    return {
        "tickets_7d": biz.get("tickets7d"),
        "tickets_open": biz.get("ticketsOpen"),
        "sla_rate": biz.get("slaRate"),
        "csat_avg": biz.get("csatAvg"),
        "expense_in_flight": biz.get("expenseInFlight"),
        "leave_in_flight": biz.get("leaveInFlight"),
        "breach_events": ops.get("breachEvents"),
        "message": (f"在途工单 {biz.get('ticketsOpen')}，近7天新增 {biz.get('tickets7d')}，"
                    f"SLA 达成 {biz.get('slaRate')}，CSAT {biz.get('csatAvg')}，"
                    f"破线事件 {ops.get('breachEvents')}，在途报销 {biz.get('expenseInFlight')} 笔"),
    }
