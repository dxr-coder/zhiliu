"""Reranking 服务"""
import os

import torch

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # 模型本地已有，跳过 HF 在线检查
from sentence_transformers import CrossEncoder
from app.logger import get_logger

log = get_logger(__name__)

_model = None  # 模型单例，全局只加载一次
_model_failed = False  # 加载失败后不再重试，直接走 fallback
MODEL_NAME = 'BAAI/bge-reranker-base'
# 粗筛阈值：实测真答案块口语问法可低至 0.29、噪声块 ≤0.09（分离明显），
# 细筛交给 LLM grade_documents；0.3 会把真答案滤掉（wifi 回归用例教训）
SCORE_THRESHOLD = 0.15  # 低于此分数的片段丢弃
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

def _get_model():
    """懒加载 cross-encoder 模型：首次慢，之后直接复用。加载失败返回 None。"""
    global _model, _model_failed
    if _model_failed:
        return None
    if _model is None:
        try:
            _model = CrossEncoder(MODEL_NAME, device=DEVICE)
        except Exception as e:
            _model_failed = True
            log.warning("reranker 模型加载失败，后续走 fallback", extra={"err": str(e)[:200]})
            return None
    return _model

def rerank_multi(queries: list[str], documents: list[dict], top_k: int = 5) -> list[dict]:
    """多问法精排：每个 query 都对全部文档打分，文档取各问法的最高分。
    动机：口语化原问（如「wifi密码是多少呀」）单独精排可能只有 0.05，
    但查询扩展出的变体（「办公网 WiFi 的密码是什么」）能到 0.8+——
    变体检索到的块不能被原问的低分压掉，取 max 才公平。
    """
    if not documents:
        return []
    if not queries:
        queries = [""]
    model = _get_model()
    if model is None:
        for doc in documents[:top_k]:
            doc['rerank_score'] = 0.0
        return documents[:top_k]
    try:
        pairs = [(q, doc['content']) for q in queries for doc in documents]
        flat = model.predict(pairs)
        n = len(documents)
        best = [0.0] * n
        for qi in range(len(queries)):
            for di in range(n):
                s_ = float(flat[qi * n + di])
                if s_ > best[di]:
                    best[di] = s_
        for doc, sc in zip(documents, best):
            doc['rerank_score'] = sc
    except Exception as e:
        from app.logger import get_logger
        get_logger(__name__).warning("多问法精排失败走 fallback", extra={"err": str(e)[:200]})
        for doc in documents[:top_k]:
            doc['rerank_score'] = 0.0
        return documents[:top_k]
    reranked = sorted(documents, key=lambda d: d['rerank_score'], reverse=True)
    reranked = [d for d in reranked if d['rerank_score'] >= SCORE_THRESHOLD]
    return reranked[:top_k]


def rerank(query: str, documents: list[dict], top_k: int = 5) -> list[dict]:
    """
        对检索结果精排。

        参数:
            query: 用户问题
            documents: hybrid_search 返回的 hit 列表
            top_k: 返回前几个结果

        返回:
            精排后的 hit 列表，每个 hit 新增 rerank_score 字段
            模型不可用时按原始顺序返回前 top_k 条（不阻断链路）
    """
    if not documents:
        return []

    model = _get_model()
    if model is None:
        # fallback：不精排，保留原始顺序，rerank_score 置 0 供下游判断
        for doc in documents[:top_k]:
            doc['rerank_score'] = 0.0
        return documents[:top_k]

    # 构造 query-document 对
    pairs = [(query, doc['content']) for doc in documents]

    try:
        # cross-encoder 打分（GPU 上批量推理）
        scores = model.predict(pairs)
    except Exception as e:
        log.warning("reranker 推理失败，走 fallback", extra={"err": str(e)[:200]})
        for doc in documents[:top_k]:
            doc['rerank_score'] = 0.0
        return documents[:top_k]

    # 附加分数并排序
    for doc, score in zip(documents, scores):
        doc['rerank_score'] = float(score)

    # 按 rerank_score 降序排序，过滤低分
    reranked = sorted(documents, key=lambda doc: doc['rerank_score'], reverse=True)
    reranked = [d for d in reranked if d["rerank_score"] >= SCORE_THRESHOLD]

    return reranked[:top_k]
