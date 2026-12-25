# 功能：导出评测 fixture（语料+用例快照）供 CI eval-gate 重建环境
# 数据流向：MySQL documents/document_chunks/eval_cases/eval_case_docs → data/eval_fixture.json
# 数据形状：{documents:[{id,filename,department,version,is_latest,chunk_count}],
#            document_chunks:[{document_id,chunk_index,content}],
#            eval_cases:[{id,question,expect_doc,category,is_answerable,is_active,ground_truth}],
#            eval_case_docs:[{case_id,doc_filename,grade}]}
# 用法：python scripts/export_eval_fixture.py   # 语料/用例重做后必须重新导出
import json
import os
import sys

# 与 main.py 同款：先加载 .env（DB 密码/API key），再 import app
from dotenv import load_dotenv
load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import get_db  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "data", "eval_fixture.json")


def main() -> int:
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("""SELECT id, filename, department, version, is_latest, chunk_count
                           FROM documents ORDER BY id""")
            docs = cur.fetchall()
            cur.execute("""SELECT document_id, chunk_index, content
                           FROM document_chunks ORDER BY document_id, chunk_index""")
            chunks = cur.fetchall()
            cur.execute("""SELECT id, question, expect_doc, category, is_answerable,
                                  is_active, ground_truth
                           FROM eval_cases ORDER BY id""")
            cases = cur.fetchall()
            cur.execute("SELECT case_id, doc_filename, grade FROM eval_case_docs ORDER BY case_id")
            case_docs = cur.fetchall()
    finally:
        db.close()

    payload = {"documents": docs, "document_chunks": chunks,
               "eval_cases": cases, "eval_case_docs": case_docs}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    print(f"exported {len(docs)} docs / {len(chunks)} chunks / "
          f"{len(cases)} cases → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
