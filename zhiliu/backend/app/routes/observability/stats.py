"""
数据统计路由

功能：提供管理后台看板的统计数据接口。
"""
from fastapi import APIRouter, Depends
from app.deps import get_current_user, require_role
from app.services.observability.stats import get_overview, get_trends
from app.services.observability.trace_store import get_trace, list_traces
from app.services.shared import hotlist

router = APIRouter(prefix="/stats", tags=["数据统计"])


@router.get("/hot-questions")
def hot_questions_route(n: int = 10, user=Depends(get_current_user)):
    # 热门问题榜（ZSet hot:questions）：登录即可看，首页「大家都在问」用
    return {"items": hotlist.top(n)}


@router.get("/overview")
def overview_route(user=Depends(require_role('admin'))):
    # 看板总览：工单量/解决率等汇总数字
    return get_overview()


@router.get("/trends")
def trends_route(days: int = 7, user=Depends(require_role('admin'))):
    # 趋势图数据，默认取最近 7 天
    return get_trends(days)


@router.get("/traces")
def traces_route(limit: int = 50, user=Depends(require_role('admin'))):
    # 最近请求链路列表（trace 监控页）
    return {"items": list_traces(limit)}


@router.get("/trace/{trace_id}")
def get_trace_route(trace_id: str, user=Depends(require_role('admin'))):
    # 按 trace_id 查一条请求链路（排查用，仅 admin 可见：含 user_id/路径/错误原文）
    return get_trace(trace_id)
