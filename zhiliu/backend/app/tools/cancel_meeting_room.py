"""取消会议室预订工具"""

SCHEMA = {
    "description": "【操作·取消会议室】用户说「取消/退订/退掉会议室」时必须调用此工具。禁止用于查询。",
    "parameters": {
        "type": "object",
        "properties": {
            "booking_id": {"type": "integer", "description": "预订ID（从查会议室结果里拿）"}
        },
        "required": ["booking_id"]
    }
}

def execute(booking_id: int, request=None) -> dict:
    from app.services.bridge.java_bridge import _call_as_user
    result = _call_as_user(request, "POST", f"/rooms/bookings/{int(booking_id)}/cancel")
    if result.get("error"):
        return {"error": result["error"]}
    data = result.get("data") or {}
    return {
        "booking_no": data.get("bookingNo"),
        "status": data.get("status"),
        "credit_delta": data.get("creditDelta", 0),
        "message": f"预订 {data.get('bookingNo')} 已取消"
                   + ("（临期取消，信用分 -1）" if data.get("status") == "late_cancel" else ""),
    }
