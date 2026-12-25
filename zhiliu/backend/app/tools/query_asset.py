"""查询IT资产工具"""

SCHEMA = {
    "description": "【查询·资产列表】用户问「资产/设备有哪些/列表」时调用。申请领用请用 apply_asset。",
    "parameters": {
        "type": "object",
        "properties": {
            "status": {
                "type": "string",
                "enum": ["stock", "assigned", "repair", "lost", "disposed"],
                "description": "资产状态（可选）"
            }
        },
        "required": []
    }
}

def execute(status: str = "", request=None) -> dict:
    from app.services.bridge.java_bridge import _call_as_user
    params = {}
    if status:
        params["status"] = status
    result = _call_as_user(request, "GET", "/assets", params=params or None)
    if result.get("error"):
        return {"error": result["error"]}
    rows = result.get("data") or []
    items = [{
        "id": r.get("id"),
        "sn": r.get("sn"),
        "name": r.get("name"),
        "status": r.get("status"),
        "holder_id": r.get("holderId"),
        "warranty_end": r.get("warrantyEnd"),
    } for r in rows[:15]]
    return {"count": len(items), "items": items,
            "message": f"共 {len(items)} 台资产" + (f"（状态={status}）" if status else "")}
