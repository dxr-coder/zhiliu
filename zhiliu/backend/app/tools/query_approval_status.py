"""查询审批待办工具"""

SCHEMA = {
    "description": "【查询】查询我当前待处理的审批事项（请假/报销等走到我这一步的单子）",
    "parameters": {"type": "object", "properties": {}, "required": []}
}

def execute(request=None) -> dict:
    from app.services.bridge.java_bridge import _call_as_user
    result = _call_as_user(request, "GET", "/approvals/todo")
    if result.get("error"):
        return {"error": result["error"]}
    rows = result.get("data") or []
    items = [{
        "instance_id": r.get("instanceId") or r.get("id"),
        "biz_type": r.get("bizType"),
        "biz_no": r.get("bizNo"),
        "step": r.get("step"),
        "status": r.get("status"),
    } for r in rows[:10]]
    if not items:
        return {"count": 0, "message": "当前没有待我处理的审批"}
    return {"count": len(items), "items": items,
            "message": f"有 {len(items)} 条审批待我处理"}
