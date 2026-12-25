"""知识库检索工具"""

SCHEMA = {
    "description": "【查询】在公司知识库（制度/规范/手册）中检索相关片段，返回最相关的前3条",
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "检索词或问题"}
        },
        "required": ["query"]
    }
}

def execute(query: str, request=None) -> dict:
    from app.services.rag.retriever import hybrid_search
    docs = hybrid_search(query, top_k=3)
    if not docs:
        return {"count": 0, "message": "知识库没有找到相关内容"}
    items = []
    for d in docs:
        meta = d.get("metadata") or {}
        items.append({
            "document": meta.get("document_name", "未知文档"),
            "snippet": (d.get("content") or "")[:160],
            "score": round(float(d.get("rerank_score") or d.get("score") or 0), 3),
        })
    return {"count": len(items), "items": items,
            "message": f"检索到 {len(items)} 条相关内容"}
