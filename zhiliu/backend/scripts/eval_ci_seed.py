# 功能：CI/本地从 fixture 重建评测环境（表 + 语料 + 用例 + Milvus 索引）
# 数据流向：data/eval_fixture.json → MySQL(documents/chunks/eval_*) → vector_store.add_documents → Milvus
# 前置：MySQL 可连；本脚本会清空并重建 documents/document_chunks/eval_* 四表数据（仅评测库）
# 用法：python scripts/eval_ci_seed.py   # 需要模型依赖（torch/pymilvus/sentence-transformers）
import json
import os
import sys

# 与 main.py 同款：先加载 .env（DB 密码/API key），再 import app
from dotenv import load_dotenv
load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import get_db  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "eval_fixture.json")

DOC_DDL = """
CREATE TABLE IF NOT EXISTS documents (
  id int NOT NULL AUTO_INCREMENT,
  filename varchar(255) NOT NULL,
  upload_time datetime DEFAULT CURRENT_TIMESTAMP,
  status varchar(20) DEFAULT 'active',
  chunk_count int DEFAULT '0',
  department varchar(20) DEFAULT NULL,
  version varchar(20) DEFAULT '1.0',
  effective_date date DEFAULT NULL,
  is_latest tinyint DEFAULT '1',
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

CHUNK_DDL = """
CREATE TABLE IF NOT EXISTS document_chunks (
  id int NOT NULL AUTO_INCREMENT,
  document_id int NOT NULL,
  chunk_index int NOT NULL,
  content text NOT NULL,
  created_at timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY document_id (document_id),
  CONSTRAINT document_chunks_ibfk_1 FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""


def main() -> int:
    if not os.path.exists(FIXTURE):
        print(f"fixture 不存在：{FIXTURE}（先跑 export_eval_fixture.py）")
        return 2
    payload = json.load(open(FIXTURE, encoding="utf-8"))
    docs = payload["documents"]
    chunks = payload["document_chunks"]
    cases = payload["eval_cases"]
    case_docs = payload["eval_case_docs"]
    print(f"[fixture] {len(docs)} docs / {len(chunks)} chunks / {len(cases)} cases")

    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute(DOC_DDL)
            cur.execute(CHUNK_DDL)
            # 清旧数据（FK 顺序：子 → 父）
            for t in ("document_chunks", "documents",
                      "eval_case_docs", "eval_cases", "eval_results", "eval_runs"):
                try:
                    cur.execute(f"TRUNCATE TABLE {t}")
                except Exception as e:
                    print(f"  truncate {t} skip: {e}")
            for d in docs:
                cur.execute("""INSERT INTO documents
                               (id, filename, department, version, is_latest, chunk_count)
                               VALUES (%s,%s,%s,%s,%s,%s)""",
                            (d["id"], d["filename"], d["department"],
                             d["version"], d["is_latest"], d["chunk_count"]))
            for c in chunks:
                cur.execute("""INSERT INTO document_chunks
                               (document_id, chunk_index, content)
                               VALUES (%s,%s,%s)""",
                            (c["document_id"], c["chunk_index"], c["content"]))
            for c in cases:
                cur.execute("""INSERT INTO eval_cases
                               (id, question, expect_doc, category, is_answerable,
                                is_active, ground_truth)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (c["id"], c["question"], c["expect_doc"], c["category"],
                             c["is_answerable"], c["is_active"], c["ground_truth"]))
            for cd in case_docs:
                cur.execute("""INSERT INTO eval_case_docs (case_id, doc_filename, grade)
                               VALUES (%s,%s,%s)""",
                            (cd["case_id"], cd["doc_filename"], cd["grade"]))
        db.commit()
        print("[mysql] 表数据重建完成")
    finally:
        db.close()

    # Milvus 索引重建（每文档先删后加，幂等）
    from app.services.rag.vector_store import add_documents, delete_by_doc_id
    by_doc = {}
    for c in chunks:
        by_doc.setdefault(c["document_id"], []).append(c)
    # 按 chunk_index 排序（fixture 导出时已排序，双保险）
    for did, rows in by_doc.items():
        rows.sort(key=lambda r: r["chunk_index"])
    dept_by_id = {d["id"]: d["department"] for d in docs}
    for did, rows in by_doc.items():
        try:
            delete_by_doc_id(did)
        except Exception:
            pass
        add_documents(did, [r["content"] for r in rows], department=dept_by_id.get(did))
    print(f"[milvus] indexed {len(by_doc)} docs")
    print("SEED OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
