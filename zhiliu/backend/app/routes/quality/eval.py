"""RAG 评测路由"""
from fastapi import APIRouter, Depends, HTTPException, Body
from app.deps import require_role
from app.services.quality.eval import (
    list_cases, list_documents, add_case, delete_case,
    run_eval, run_generation_eval, start_generation_job, get_job,
    list_runs, get_run_detail, compare_runs,
)

router = APIRouter(prefix="/eval", tags=["RAG评测"])
admin = Depends(require_role('admin'))

@router.get("/documents")
def documents_route(user=admin):
    return list_documents()

@router.get("/cases")
def cases_route(user=admin):
    return list_cases()

@router.post("/cases")
def add_case_route(payload: dict = Body(...), user=admin):
    # Body: 正例 {"question", "category", "docs": [{"filename", "grade": 2|1}, ...]}
    #        负例 {"question", "category": "unanswerable", "is_answerable": false, "docs": []}
    return add_case(payload)

@router.delete("/cases/{case_id}")
def delete_case_route(case_id: int, user=admin):
    return delete_case(case_id)

@router.post("/run")
def run_route(variant: str, note: str = "", rewrite: bool = False, rerank: bool = True,
              limit: int = None, rerun_failed: bool = False, user=admin):
    # rewrite=True：检索前先经查询重写层（LLM 改写）；与 variant（top_k+2）正交
    # limit：smoke 门禁只跑前 N 条；rerun_failed：只补跑上次未命中的正例
    return run_eval(variant, note, rewrite=rewrite, rerank=rerank,
                    limit=limit, rerun_failed=rerun_failed)

@router.post("/run-generation")
def run_generation_route(variant: str, note: str = "", rewrite: bool = False,
                         sync: bool = False, limit: int = None, resume: bool = False,
                         user=admin):
    # 默认异步：起 daemon 线程立即返回 {job_id}，前端轮询 /eval/job/{id} 看进度
    # limit：smoke 小样本；resume=True：接续最近一个 running 的断点 run（崩溃/重启后续跑）
    # sync=true 走同步路径（curl 冒烟用；大样本别用，HTTP 会挂）
    if sync:
        return run_generation_eval(variant, note, rewrite=rewrite,
                                   limit=limit, resume=resume)
    return start_generation_job(variant, note, rewrite=rewrite,
                                limit=limit, resume=resume)

@router.post("/agent-run")
def agent_run_route(payload: dict, user=admin):
    """Agent 工具调用评测（真 LLM + 捕获桩）：手动跑，token 预算约定不进 CI。"""
    from app.services.quality.eval import run_agent_eval
    return run_agent_eval(limit=(payload or {}).get("limit"))


@router.post("/ragas")
def ragas_route(payload: dict, user=admin):
    """RAGAS 四分离线评分：读 generation run 的 answer+全文 contexts+GT，不重新生成。
    断点：40/批写 var/ragas_ckpt_{run_id}.json，中断后同 run_id 重调自动续跑。"""
    from app.services.quality.eval import run_ragas
    run_id = (payload or {}).get("run_id")
    if not run_id:
        raise HTTPException(400, "缺少 run_id")
    return run_ragas(int(run_id), limit=(payload or {}).get("limit"))


@router.get("/job/{job_id}")
def job_route(job_id: str, user=admin):
    # {status: running|done|error, done, total, phase, run_id, error}
    # 内存表单进程专用；服务重启 → 404；running 超 45 分钟自动判 error（--reload 杀线程兜底）
    return get_job(job_id)

@router.get("/runs")
def runs_route(user=admin):
    return list_runs()

@router.get("/runs/{run_id}")
def run_detail_route(run_id: int, user=admin):
    # results 每行带 category/is_answerable（LEFT JOIN，用例删了也能看历史）
    # run.slices：{category: {n, n_answerable, n_negative, hit1, recall5, mrr, ndcg5,
    #                        faithfulness, relevance, refusal_rate}} 读时聚合
    return get_run_detail(run_id)

@router.get("/compare")
def compare_route(a_id: int, b_id: int, user=admin):
    # 配对显著性：Hit@1 用 exact McNemar，连续指标（含生成层 F/R/refusal）用 paired bootstrap
    # 回归门禁：某指标 Δ 的 95% CI 完全在 0 以下 = 显著劣化应拦截
    return compare_runs(a_id, b_id)
