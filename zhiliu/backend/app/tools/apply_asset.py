"""申请领用资产工具"""

SCHEMA = {
    "description": "【操作·领用设备】用户说「申请/领用/申领/领设备」时必须调用此工具。禁止用于查询资产列表。",
    "parameters": {
        "type": "object",
        "properties": {
            "asset_id": {"type": "integer", "description": "资产ID（先用 query_asset 查在库资产再申领）"}
        },
        "required": ["asset_id"]
    }
}

def execute(asset_id: int, request=None) -> dict:
    from app.services.bridge.java_bridge import _call_as_user
    result = _call_as_user(request, "POST", f"/assets/{int(asset_id)}/apply")
    if result.get("error"):
        return {"error": result["error"]}
    data = result.get("data") or {}
    return {
        "asset_id": data.get("id"),
        "sn": data.get("sn"),
        "name": data.get("name"),
        "status": data.get("status"),
        "message": f"已申请领用 {data.get('name')}（SN:{data.get('sn')}），状态 {data.get('status')}",
    }
