"""CSAT 满意度路由"""
from fastapi import APIRouter, Depends
from app.deps import get_current_user, require_role
from app.services.quality.csat import submit_csat, get_csat, get_csat_stats

router = APIRouter(prefix="/csat", tags=["满意度"])

# 顺序坑：stats 必须在 /{ticket_id} 前面，否则 "stats" 被当成 ticket_id 去转 int，422
@router.get("/stats")
def stats_route(user=Depends(require_role('admin'))):
    return get_csat_stats()

@router.get("/{ticket_id}")
def get_route(ticket_id: int, user=Depends(get_current_user)):
    row = get_csat(ticket_id)
    # 归属校验：非 admin 只能读到自己的评分（他人评分/无记录一律返回空，不泄漏存在性）
    if row and (user or {}).get("role") != "admin" and row.get("user_id") != user.get("user_id"):
        return None
    return row

@router.post("/{ticket_id}")
def submit_route(ticket_id: int, score: int, comment: str = "", user=Depends(get_current_user)):
    # 简单类型参数走 query string，跟项目惯例一致
    return submit_csat(ticket_id, user, score, comment)
