"""
混合检索服务

功能：BM25 关键词检索 + 向量语义检索 + RRF 融合排序。
"""
from concurrent.futures import ThreadPoolExecutor
from app.database import get_db
from app.config import QUERY_EXPAND
from app.services.rag.reranker import rerank, rerank_multi
from app.services.rag.vector_store import search as semantic_search, sparse_search
from app.services.rag.rrf import rrf_fuse
import contextvars

ab_variant_var = contextvars.ContextVar('ab_variant', default='A')
# 消融开关：True=开精排（默认），False=关精排（只保留 RRF 原序）
rerank_enabled = contextvars.ContextVar('rerank_enabled', default=True)



def keyword_search(query: str, top_k: int = 10, department: str = None) -> list[dict]:
    """BM25 关键词检索（Milvus 服务端 BM25：jieba 分词 + SPARSE_INVERTED_INDEX）
    迁移说明：原 MySQL FULLTEXT ngram 方案已下线，关键词路与稠密路统一进 Milvus 单 collection
    （与进销存同口径）；命中形状保持 {content, metadata, score, source} 不变。
    """
    return sparse_search(query, top_k=top_k, department=department)


def expand_queries(query: str) -> list[str]:
    """查询扩展：LLM 改写 2 个同义/口语化问法（进销存同口径）。
    QUERY_EXPAND=0 或调用失败 → 返回空（fail-open，只用原问）。"""
    if not QUERY_EXPAND:
        return []
    try:
        from app.services.chat.model_router import call_llm_router
        out = call_llm_router(
            [{"role": "system",
              "content": "你是查询扩展器。把用户问题改写成2个不同说法的等价问句"
                         "（同义词、口语化、换句式），只输出两行，不要编号不要解释。"},
             {"role": "user", "content": "原问题：" + query + "\n改写（两行）："}],
            task_type="rewrite", max_tokens=120, fallback="")
        variants = [ln.strip(" -•\t") for ln in (out or "").splitlines() if ln.strip()]
        return [v for v in variants[:2] if v and v != query][:2]
    except Exception:
        return []


def hybrid_search(query: str, top_k: int = 5, department: str = None,
                  expand: bool = False) -> list[dict]:
    """混合检索：(可选查询扩展) + BM25 + 向量 + RRF 融合 + 精排
    expand=True 时 LLM 改写 2 个同义问法多路召回（仅主 RAG 循环开，工具/门控不开）。
    """
    if ab_variant_var.get() == "B":
        top_k = top_k + 2  # 实验组：检索候选更广，所有 agent 走这一个漏斗
    candidate_count = top_k * 2
    queries = [query]
    if expand:
        queries += expand_queries(query)

    # 双路 × 多问法并行检索（原问排最前 → RRF 天然原问优先）
    with ThreadPoolExecutor(max_workers=len(queries) * 2) as ex:
        futs = []
        for q in queries:
            futs.append(ex.submit(keyword_search, q, candidate_count, department=department))
            futs.append(ex.submit(semantic_search, q, candidate_count, department=department))
        pairs = [f.result() for f in futs]
    kw_results, vec_results = [], []
    for i in range(0, len(pairs), 2):
        kw_results += pairs[i]
        vec_results += pairs[i + 1]

    # RRF 融合（公式在 rrf.py 纯函数，被 pytest 锁死；同 key 去重）
    # 精排候选池 ≥20（进销存口径 max(20, top_k*2)）——池太小会把高分块在 RRF 阶段就截掉
    results = rrf_fuse(kw_results, vec_results, max(top_k, 10))

    if rerank_enabled.get():
        # 多问法时精排取各问法最高分（防原问口语化压分），单问法走原 rerank
        if len(queries) > 1:
            results = rerank_multi(queries, results, top_k=top_k)
        else:
            results = rerank(query, results, top_k=top_k)
    else:
        results = results[:top_k]
        for d in results:
            d.setdefault('rerank_score', 0.0)

    # 批量查询文档名，用于引用溯源
    doc_ids = list(set(h['metadata'].get('doc_id') for h in results if h.get('metadata', {}).get('doc_id')))
    if doc_ids:
        db = get_db()
        # 一次查出所有 doc_id 对应的文件名，省得逐条查
        try:
            with db.cursor() as cur:
                placeholders = ','.join(['%s'] * len(doc_ids))
                cur.execute(f"SELECT id, filename FROM documents WHERE id IN ({placeholders})", doc_ids)
                name_map = {row['id']: row['filename'] for row in cur.fetchall()}
        finally:
            db.close()
        for h in results:
            doc_id = h.get('metadata', {}).get('doc_id')
            if doc_id in name_map:
                h['metadata']['document_name'] = name_map[doc_id]

    return results
