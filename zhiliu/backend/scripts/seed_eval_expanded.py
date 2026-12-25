# -*- coding: utf-8 -*-
"""
扩写增量评测集（语料生产级扩充后的第二批题）
功能：对 28 篇已扩充到 3000~4700 字的文档，各出 2 道新题，
      专考扩写新增内容（操作流程/监督检查/罚则/附则），避开已有问题的考点。
数据流：document_chunks 全文 + 该文档已有问题清单 → LLM 出题(Q+GT 逐字摘录)
      → 8字滑窗(step=4)≥50% 校验 → eval_cases + eval_case_docs(grade=2)
数据形状：同 seed_eval_multiformat；幂等按 question 去重
用法：D:/Anaconda/envs/researchflow/python.exe scripts/seed_eval_expanded.py
token 预算：28 篇 × 2 题 × (1出题+0.3重试) ≈ 70 次 rewrite 档调用
"""
import os
import re
import sys

from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import get_db  # noqa: E402
from app.services.chat.model_router import call_llm_router  # noqa: E402

WINDOW, STEP, MIN_COVER = 8, 4, 0.5

# 28 篇已扩充文档（与 seed_eval_multiformat 同清单）
DOC_CATEGORY = {
    "信息安全事件应急预案.pdf": "it",
    "数据中心机房准入管理规定.pdf": "it",
    "网络安全等级保护实施细则.pdf": "it",
    "办公区门禁与访客证管理规定.pdf": "admin",
    "机密信息分级管理办法.pdf": "it",
    "IT故障升级与应急响应流程.pdf": "it",
    "印章与合同用印管理规定.pdf": "admin",
    "年度调薪方案宣贯要点.pdf": "hr",
    "远程办公管理办法.docx": "admin",
    "IT服务台值班交接模板.docx": "it",
    "供应商服务级别协议SLA模板.docx": "it",
    "信息安全承诺书模板.docx": "it",
    "新员工入职IT开通清单.docx": "hr",
    "变更管理实施规范.docx": "it",
    "问题管理与根因分析规范.docx": "it",
    "IT预算编制模板2026.xlsx": "finance",
    "资产盘点差异汇总表.xlsx": "admin",
    "差旅报销标准速查表.xlsx": "finance",
    "SLA达成率统计报表.xlsx": "it",
    "部门培训学时统计表.xlsx": "hr",
    "软件License台账.xlsx": "it",
    "会议室使用率月报.xlsx": "admin",
    "新员工IT安全培训.pptx": "it",
    "ITSM流程宣贯.pptx": "it",
    "数据备份与恢复演练.pptx": "it",
    "费用报销系统操作培训.pptx": "finance",
    "办公网络使用规范培训.pptx": "it",
    "2026 IT战略规划汇报.pptx": "it",
}

QA_PROMPT = """从【文档原文】出 2 道问答题。硬性要求：
1. 问的是原文里**明确写了**的事实（数字、时限、流程、罚则、标准）；
2. 答案必须**逐字摘录原文原句**，能与原文一字不差对上；
3. **避开下面已有问题的考点**——优先考操作流程、监督检查、违规处理、附则（解释权/生效日期/修订记录）等已有题没覆盖的内容；
4. 两题覆盖原文不同位置；
5. 严格按下面格式输出，不要任何其他文字：
Q1: ……
A1: ……
Q2: ……
A2: ……

【文档原文】
{doc}

【已有问题（不要重复考点）】
{existing}"""

RETRY_PROMPT = """你上一版答案没有逐字出现在原文里。重写要求：**逐字摘录**包含答案的原句，禁止改写。
上一版：{prev}
【文档原文】
{doc}

【问题】{q}

参考答案："""


def coverage(gt: str, text: str) -> float:
    gt = (gt or "").strip()
    if not gt or not text:
        return 0.0
    if len(gt) <= WINDOW:
        return 1.0 if gt in text else 0.0
    wins = [gt[i:i + WINDOW] for i in range(0, len(gt) - WINDOW + 1, STEP)]
    return round(sum(1 for w in wins if w in text) / len(wins), 4)


def primary_text(cur, filename: str) -> str:
    cur.execute("""SELECT c.content FROM document_chunks c
                   JOIN documents d ON d.id = c.document_id
                   WHERE d.filename = %s AND d.is_latest = 1
                   ORDER BY c.chunk_index""", (filename,))
    parts = [re.sub(r"^【[^】]+】", "", r["content"] or "") for r in cur.fetchall()]
    return "\n".join(parts)


def existing_questions(cur, filename: str) -> list[str]:
    cur.execute("""SELECT question FROM eval_cases
                   WHERE expect_doc = %s AND is_active = 1""", (filename,))
    return [r["question"] for r in cur.fetchall()]


def gen_qa(doc: str, existing: list[str]) -> list[tuple[str, str]]:
    out = call_llm_router(
        [{"role": "user", "content": QA_PROMPT.format(
            doc=doc, existing="\n".join(f"- {q}" for q in existing) or "（无）")}],
        task_type="rewrite", max_tokens=900, timeout=180, fallback="")
    pairs = []
    for m in re.finditer(r"Q\d[:：]\s*(.+?)\s*\nA\d[:：]\s*(.+?)(?=\nQ\d[:：]|$)",
                         out or "", re.S):
        q, a = m.group(1).strip(), m.group(2).strip()
        if q and a:
            pairs.append((q, a))
    return pairs[:2]


def insert_case(cur, db, question, expect_doc, category, gt) -> str:
    cur.execute("SELECT id FROM eval_cases WHERE question = %s", (question,))
    if cur.fetchone():
        return "skip"
    cur.execute(
        """INSERT INTO eval_cases (question, expect_doc, category, is_answerable, is_active, ground_truth)
           VALUES (%s, %s, %s, 1, 1, %s)""",
        (question, expect_doc, category, gt),
    )
    cur.execute("INSERT INTO eval_case_docs (case_id, doc_filename, grade) VALUES (LAST_INSERT_ID(), %s, 2)",
                (expect_doc,))
    db.commit()
    return "new"


def main():
    db = get_db()
    stats = {"new": 0, "skip": 0, "failed": 0}
    try:
        with db.cursor() as cur:
            for filename, category in DOC_CATEGORY.items():
                doc = primary_text(cur, filename)
                if len(doc) < 1500:
                    print(f"[skip-small] {filename} {len(doc)}字")
                    continue
                existing = existing_questions(cur, filename)
                pairs = gen_qa(doc, existing)
                if not pairs:
                    stats["failed"] += 1
                    print(f"[gen-fail] {filename}")
                    continue
                for q, a in pairs:
                    # 与已有题重复（文本近似）→ 跳过
                    if any(q.strip() == e.strip() for e in existing):
                        stats["skip"] += 1
                        continue
                    cov = coverage(a, doc)
                    if cov < MIN_COVER:
                        out2 = call_llm_router(
                            [{"role": "user", "content": RETRY_PROMPT.format(
                                prev=a, doc=doc, q=q)}],
                            task_type="rewrite", max_tokens=400, timeout=120, fallback="")
                        a2 = (out2 or "").strip()
                        if coverage(a2, doc) >= cov:
                            a, cov = a2, coverage(a2, doc)
                    if cov < MIN_COVER:
                        stats["failed"] += 1
                        print(f"[low-cov {cov}] {filename} | {q[:26]}")
                        continue
                    r = insert_case(cur, db, q, filename, category, a)
                    stats[r] += 1
                    print(f"[{r} {cov}] {filename} | {q[:34]}")
    finally:
        db.close()
    print(f"\n完成 new={stats['new']} skip={stats['skip']} failed={stats['failed']}")
    return 0 if stats["failed"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
