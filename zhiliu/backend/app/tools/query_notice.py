"""查询站内公告/通知工具"""

SCHEMA = {
    "description": "【查询】查询我的站内通知公告（审批提醒/工单更新/SLA预警等）",
    "parameters": {"type": "object", "properties": {}, "required": []}
}

def execute(request=None) -> dict:
    from app.services.bridge.java_bridge import _call_as_user
    result = _call_as_user(request, "GET", "/notices")
    if result.get("error"):
        return {"error": result["error"]}
    rows = result.get("data") or []
    items = [{
        "type": r.get("type"),
        "title": r.get("title"),
        "body": r.get("body"),
        "read": bool(r.get("readFlag")),
        "created_at": r.get("createdAt"),
    } for r in rows[:10]]
    unread = sum(1 for i in items if not i["read"])
    return {"count": len(items), "unread": unread, "items": items,
            "message": f"共 {len(items)} 条通知（{unread} 条未读）"}
