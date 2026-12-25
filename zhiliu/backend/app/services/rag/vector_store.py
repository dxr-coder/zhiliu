"""向量存储服务（Milvus Lite）
数据流：chunk 列表 → bge-m3 稠密向量化 + 服务端 BM25 稀疏 → Milvus 单 collection
        query → dense AnnSearch / sparse AnnSearch 各自召回 → 上层 RRF 融合 → 精排
schema（与进销存同口径）：
  text: jieba + cnalphanumonly 分析器；BM25 函数(text→sparse，k1=1.2 b=0.75)
  sparse: SPARSE_INVERTED_INDEX / DAAT_MAXSCORE
  dense: HNSW / IP / M=16 / efConstruction=64；dim=1024(bge-m3)
数据形状：hit = {content, metadata:{doc_id, chunk_index, department, document_name}, score, source}
部署：Milvus Lite（本地文件 var/milvus/zhiliu_rag.db，免 Docker）；URI 可切 :19530 standalone
并发：Lite/pymilvus 线程不安全 → 全部客户端操作走一把 _lock 串行（同进销存口径）
"""
import os
import threading

from app.config import MILVUS_URI
from app.services.knowledge_base.embedding import embed_query, embed_texts

COLLECTION = "knowledge_base"
DENSE_DIM = 1024  # bge-m3；换模型必须同步改 dim 并 reset_collection 重建
_search_lock = threading.Lock()  # Lite 客户端串行化（检索双路在 ThreadPool 里并发调用）

_client = None
_ready = False


def _get_client():
    global _client
    if _client is None:
        from pymilvus import MilvusClient
        os.makedirs(os.path.dirname(MILVUS_URI), exist_ok=True)
        _client = MilvusClient(uri=MILVUS_URI)
    return _client


def _ensure_collection():
    """建表（幂等）：进销存同款 schema + 索引参数。调用方须已持 _search_lock。"""
    global _ready
    client = _get_client()
    if _ready and client.has_collection(COLLECTION):
        return client
    if client.has_collection(COLLECTION):
        _ready = True
        return client
    from pymilvus import DataType, Function, FunctionType, IndexType

    schema = client.create_schema()
    schema.add_field("id", DataType.INT64, is_primary=True, auto_id=True)
    schema.add_field("text", DataType.VARCHAR, max_length=6000, enable_analyzer=True,
                     analyzer_params={"tokenizer": "jieba", "filter": ["cnalphanumonly"]})
    schema.add_field("doc_id", DataType.VARCHAR, max_length=64)
    schema.add_field("document_name", DataType.VARCHAR, max_length=1000)
    schema.add_field("chunk_index", DataType.INT64)
    schema.add_field("department", DataType.VARCHAR, max_length=32)
    schema.add_field("sparse", DataType.SPARSE_FLOAT_VECTOR)
    schema.add_field("dense", DataType.FLOAT_VECTOR, dim=DENSE_DIM)
    schema.add_function(Function(
        name="text_bm25_emb",
        input_field_names=["text"],
        output_field_names=["sparse"],
        function_type=FunctionType.BM25,
    ))
    ip = client.prepare_index_params()
    ip.add_index("sparse", index_name="sparse_inverted_index",
                 index_type="SPARSE_INVERTED_INDEX", metric_type="BM25",
                 params={"inverted_index_algo": "DAAT_MAXSCORE",
                         "bm25_k1": 1.2, "bm25_b": 0.75})
    ip.add_index("dense", index_name="dense_hnsw", index_type=IndexType.HNSW,
                 metric_type="IP", params={"M": 16, "efConstruction": 64})
    client.create_collection(collection_name=COLLECTION, schema=schema, index_params=ip)
    _ready = True
    return client


def _load(client):
    try:
        client.load_collection(COLLECTION)
    except Exception:
        pass  # Lite 某些版本自动 load


def _dept_expr(department: str | None) -> str | None:
    """department 过滤：本部门 + 通用(all) + 历史空值(空串)"""
    if not department:
        return None
    d = department.replace('"', "")
    return f'(department == "{d}" or department == "all" or department == "")'


def _to_hit(ent, score: float, source: str) -> dict:
    doc_id_str = str(ent.get("doc_id") or "0")
    try:
        doc_id = int(doc_id_str)
    except ValueError:
        doc_id = 0
    return {
        "content": ent.get("text") or "",
        "metadata": {
            "doc_id": doc_id,
            "chunk_index": int(ent.get("chunk_index") or 0),
            "department": ent.get("department") or "all",
            "document_name": ent.get("document_name") or "",
        },
        "score": float(score),
        "source": source,
    }


def add_documents(doc_id: int, chunks: list[str], department: str = None,
                  filename: str = ""):
    """写入一篇文档的全部切片：dense 手动向量化，sparse 由服务端 BM25 从 text 生成。
    filename 写入 document_name（命中可直接带出处；不传时上层用 MySQL 回填）。"""
    if not chunks:
        return
    vectors = embed_texts(chunks)
    dept = department or "all"
    with _search_lock:
        client = _ensure_collection()
        _load(client)
        rows = []
        for i, (chunk, vec) in enumerate(zip(chunks, vectors)):
            rows.append({
                "text": chunk[:6000],
                "doc_id": str(doc_id),
                "document_name": (filename or "")[:1000],
                "chunk_index": i,
                "department": dept,
                "dense": [float(x) for x in vec],
            })
        client.insert(COLLECTION, rows)


def search(query: str, top_k: int = 5, department: str = None) -> list[dict]:
    """稠密向量检索（bge-m3 / HNSW IP）"""
    q = embed_query(query)
    expr = _dept_expr(department)
    with _search_lock:
        client = _ensure_collection()
        _load(client)
        if not client.has_collection(COLLECTION):
            return []
        # pymilvus 3.x：param→search_params、expr→filter；结果 Hit{distance, entity}，顺序即优劣
        results = client.search(
            collection_name=COLLECTION, data=[q], anns_field="dense",
            search_params={"metric_type": "IP"}, limit=top_k, filter=expr or "",
            output_fields=["text", "doc_id", "chunk_index", "department", "document_name"],
        )
    hits = []
    for h in results[0] if results else []:
        hits.append(_to_hit(h["entity"], h["distance"], "semantic"))
    return hits


def sparse_search(query: str, top_k: int = 10, department: str = None) -> list[dict]:
    """BM25 稀疏检索（jieba 分词 + 服务端 BM25 函数）——替代原 MySQL FULLTEXT 关键词路"""
    expr = _dept_expr(department)
    with _search_lock:
        client = _ensure_collection()
        _load(client)
        if not client.has_collection(COLLECTION):
            return []
        results = client.search(
            collection_name=COLLECTION, data=[query], anns_field="sparse",
            search_params={"metric_type": "BM25"}, limit=top_k, filter=expr or "",
            output_fields=["text", "doc_id", "chunk_index", "department", "document_name"],
        )
    hits = []
    for h in results[0] if results else []:
        # BM25 的 distance 仅用于展示；排序方向由 Milvus 保证（返回即最优在前）
        hits.append(_to_hit(h["entity"], h["distance"], "keyword"))
    return hits


def delete_by_doc_id(doc_id: int):
    """删除某个文档的全部向量（版本翻转/删文档时调用）"""
    with _search_lock:
        client = _ensure_collection()
        _load(client)
        try:
            client.delete(COLLECTION, filter=f'doc_id == "{int(doc_id)}"')
        except Exception as e:
            # 删除失败会留孤儿向量（检索命中已删文档）——必须留痕，靠 reset 兜底
            import logging
            logging.getLogger("rag.vector_store").warning(
                "delete_by_doc_id failed doc_id=%s: %s", doc_id, e)


def reset_collection():
    """删除并重建 collection（换 embedding 模型/维度或迁移后全量重建用）"""
    global _ready
    with _search_lock:
        client = _get_client()
        try:
            if client.has_collection(COLLECTION):
                client.drop_collection(COLLECTION)
        except Exception:
            pass
        _ready = False
        _ensure_collection()


def all_doc_ids() -> list[int]:
    """库内全部 doc_id（运维巡检：与 MySQL 对账找孤儿/缺向量）"""
    with _search_lock:
        client = _ensure_collection()
        _load(client)
        try:
            rows = client.query(COLLECTION, filter="", output_fields=["doc_id"], limit=16384)
        except Exception:
            return []
    ids = set()
    for r in rows:
        try:
            ids.add(int(r.get("doc_id") or 0))
        except ValueError:
            continue
    return sorted(ids)


def count() -> int:
    with _search_lock:
        client = _ensure_collection()
        try:
            return int(client.get_collection_stats(COLLECTION).get("row_count", 0))
        except Exception:
            return 0
