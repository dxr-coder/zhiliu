"""查询工单进度工具"""

SCHEMA = {
    "description": "【查询】查询工单进度：给工单号或关键词查匹配工单，不给则查最近工单列表",
    "parameters": {
        "type": "object",
        "properties": {
            "keyword": {"type": "string", "description": "工单号或标题关键词（可选）"}
        },
        "required": []
    }
}

def execute(keyword: str = "", request=None) -> dict:
    from app.services.bridge.java_bridge import _call_as_user
    params = {"page": 1, "page_size": 10}
    if keyword:
        params["keyword"] = keyword
    result = _call_as_user(request, "GET", "/tickets", params=params)
    if result.get("error"):
        return {"error": result["error"]}
    data = result.get("data") or {}
    rows = data.get("records") or data.get("list") or []
    items = [{
        "ticket_no": r.get("ticketNo"),
        "title": r.get("title"),
        "status": r.get("status"),
        "priority": r.get("priority"),
        "sla_deadline": r.get("slaDeadline"),
    } for r in rows[:10]]
    if not items:
        return {"count": 0, "message": "没有找到匹配的工单"}
    return {"count": len(items), "items": items,
            "message": f"共 {len(items)} 条工单"}
