# -*- coding: utf-8 -*-
"""
知识库全量重建（换切分策略 / 换 embedding 模型后用）
功能：遍历 docs/knowledge/ 全部文件 → parse→clean→split(新策略+breadcrumb)
      → MySQL 原位替换 chunks（同 filename 保留 doc_id/版本/部门，不升版本）
      → reset Milvus collection → GPU(bge-m3 CUDA FP16) 批量向量化写入
数据流：磁盘文件 → parser → cleaner → chunker → MySQL(document_chunks) → Milvus(knowledge_base)
数据形状：每篇产出 chunks[]（450字/80overlap，头部【文件名】）；报告 {docs, chunks, device, elapsed}
用法：D:/Anaconda/envs/researchflow/python.exe scripts/reindex_kb.py
注意：会清空重建 Milvus collection；跑之前确保没有正在写入的上传请求
"""
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import get_db  # noqa: E402
from app.services.knowledge_base.chunk import split_text  # noqa: E402
from app.services.knowledge_base.cleaner import clean_text  # noqa: E402
from app.services.knowledge_base.embedding import DEVICE, embed_texts  # noqa: E402
from app.services.knowledge_base.parser import parse_file  # noqa: E402
from app.services.rag.vector_store import add_documents, reset_collection  # noqa: E402

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs" / "knowledge"
EXTS = {".md", ".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".html"}


def load_dept_map() -> dict:
    """复用 upload_kb 的文件名→部门映射（新文件默认 all）"""
    try:
        from upload_kb import DEPT
        return DEPT
    except Exception:
        return {}


def main():
    files = sorted(f for f in DOCS_DIR.iterdir() if f.suffix.lower() in EXTS)
    if not files:
        print("目录无文件:", DOCS_DIR)
        sys.exit(1)
    dept_map = load_dept_map()

    # 现有文档索引：filename -> (doc_id, department)
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("SELECT id, filename, department FROM documents WHERE is_latest = 1")
            existing = {r["filename"]: (r["id"], r["department"]) for r in cur.fetchall()}
    finally:
        db.close()

    print(f"文件 {len(files)} 篇，库内已有 {len(existing)} 篇；embedding device={DEVICE}")
    t_all = time.time()

    # 1) Milvus 全量重建（换模型/维度或迁移后必须 reset）
    reset_collection()
    print("Milvus collection 已重建")

    total_chunks = 0
    failed = []
    for i, path in enumerate(files, 1):
        t0 = time.time()
        # 单篇 try：一篇 parse/embed 抛错不中断整轮（reset 后中断会留下半套索引）
        try:
            raw = path.read_bytes()
            text = parse_file(path.name, raw)
            text = clean_text(text)
            chunks = split_text(text, filename=path.name)
            if not chunks:
                print(f"[{i}/{len(files)}] {path.name} → 0 片，跳过")
                continue

            # 2) MySQL 原位替换（保留 doc_id / version / department；不升版本）
            db = get_db()
            try:
                with db.cursor() as cur:
                    if path.name in existing:
                        doc_id, dept = existing[path.name]
                        cur.execute("DELETE FROM document_chunks WHERE document_id = %s", (doc_id,))
                        cur.execute(
                            "UPDATE documents SET chunk_count = %s, status = 'active' WHERE id = %s",
                            (len(chunks), doc_id),
                        )
                    else:
                        dept = dept_map.get(path.name, "all")
                        cur.execute(
                            "INSERT INTO documents (filename, status, chunk_count, department, version, is_latest)"
                            " VALUES (%s, 'active', %s, %s, '1.0', 1)",
                            (path.name, len(chunks), dept),
                        )
                        doc_id = cur.lastrowid
                        existing[path.name] = (doc_id, dept)
                    cur.executemany(
                        "INSERT INTO document_chunks (document_id, chunk_index, content) VALUES (%s, %s, %s)",
                        [(doc_id, idx, c) for idx, c in enumerate(chunks)],
                    )
                db.commit()
            finally:
                db.close()

            # 3) GPU 批量向量化 + 写 Milvus（document_name 一并落库）
            add_documents(doc_id, chunks, department=dept, filename=path.name)
        except Exception as e:
            failed.append(path.name)
            print(f"[{i}/{len(files)}] {path.name} → FAIL {type(e).__name__}: {e}", flush=True)
            continue
        total_chunks += len(chunks)
        print(f"[{i}/{len(files)}] {path.name} → {len(chunks)} 片  ({time.time()-t0:.1f}s)")

    print(f"\n完成：{len(files)} 篇 / {total_chunks} 片 / device={DEVICE} / 总耗时 {time.time()-t_all:.1f}s")
    if failed:
        print(f"失败 {len(failed)} 篇（需单独重跑）：{failed}")
        sys.exit(2)


if __name__ == "__main__":
    main()
