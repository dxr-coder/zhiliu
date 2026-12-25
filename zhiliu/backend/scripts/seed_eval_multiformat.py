# -*- coding: utf-8 -*-
"""
多格式语料评测集扩容（语料重做后测试集重建的新增部分）
功能：对 28 篇 pdf/docx/xlsx/pptx 新语料，LLM 生成 Q+GT（逐字摘录原文），
      8字滑窗(step=4)≥50% 验证，不过自动重试一次；另补口语化正例与不可回答负例。
数据流：document_chunks(原文) → LLM 生成 → coverage 校验 → eval_cases + eval_case_docs
数据形状：eval_cases{question, expect_doc, category, is_answerable=1, ground_truth}
         eval_case_docs{case_id, doc_filename, grade=1}
幂等：按 question 去重，已存在跳过；重复执行安全
用法：D:/Anaconda/envs/researchflow/python.exe scripts/seed_eval_multiformat.py
token 预算：~60 题 × (1生成+0.3重试) 次 fast 档调用
"""
import json
import os
import re
import sys

from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import get_db  # noqa: E402
from app.services.chat.model_router import call_llm_router  # noqa: E402

WINDOW, STEP, MIN_COVER = 8, 4, 0.5

# 28 篇新语料 → 类别（与 eval_cases.category 口径一致）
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

GEN_PROMPT = """从【文档原文】中为【问题】写标准参考答案。硬性要求：
1. **逐字摘录原文原句**（可跨句拼接），禁止改写/概括/换说法——答案必须能在原文里一字不差找到；
2. 不引入原文没有的数字或条款；1~3 句，直接给答案不要解释。
【文档原文】
{doc}

【问题】{q}

参考答案："""

RETRY_PROMPT = """你上一版答案没有逐字出现在原文里（你改写了）。重写要求：
**逐字摘录**包含答案的原句，禁止任何改写。
上一版：{prev}
【文档原文】
{doc}

【问题】{q}

参考答案："""

QA_GEN_PROMPT = """从【文档原文】出 2 道问答题。硬性要求：
1. 问的是原文里**明确写了**的事实（数字、时限、流程、标准）；
2. 答案必须**逐字摘录原文原句**，能与原文一字不差对上；
3. 两题覆盖原文不同位置；
4. 严格按下面格式输出，不要任何其他文字：
Q1: ……
A1: ……
Q2: ……
A2: ……

【文档原文】
{doc}"""

# 口语化正例（category=colloquial，问法口语但答案仍可摘录）
COLLOQUIAL = [
    ("进机房要提前几天打招呼啊？", "数据中心机房准入管理规定.pdf", "colloquial"),
    ("远程办公一个月能报多少网费？", "远程办公管理办法.docx", "colloquial"),
    ("文件删了还能捞回来不，多久内？", "数据备份与恢复管理办法.md", "colloquial"),
    ("笔记本坏了按几年折旧赔来着？", "固定资产折旧与盘点制度.md", "colloquial"),
]

# 不可回答负例（已对全库 LIKE 双重核验 count=0，且与既有 15 条负例不重复）
NEGATIVES = [
    "公司团建旅游一般去哪，多久组织一次？",
    "员工宿舍是几人间，每个月租金多少？",
    "公司有下午茶吗，每周几发？",
    "司龄奖满几年发一次，发多少？",
]


def coverage(gt: str, text: str) -> float:
    gt = (gt or "").strip()
    if not gt or not text:
        return 0.0
    if len(gt) <= WINDOW:
        return 1.0 if gt in text else 0.0
    wins = [gt[i:i + WINDOW] for i in range(0, len(gt) - WINDOW + 1, STEP)]
    hit = sum(1 for w in wins if w in text)
    return round(hit / len(wins), 4)


def primary_text(cur, filename: str) -> str:
    cur.execute("""SELECT c.content FROM document_chunks c
                   JOIN documents d ON d.id = c.document_id
                   WHERE d.filename = %s AND d.is_latest = 1
                   ORDER BY c.chunk_index""", (filename,))
    parts = [re.sub(r"^【[^】]+】", "", r["content"] or "") for r in cur.fetchall()]
    return "\n".join(parts)


def gen_gt(doc: str, question: str) -> str:
    out = call_llm_router([{"role": "user", "content": GEN_PROMPT.format(doc=doc, q=question)}],
                          task_type="rewrite", max_tokens=400, fallback="")
    return (out or "").strip()


def gen_gt_retry(doc: str, question: str, prev: str) -> str:
    out = call_llm_router([{"role": "user", "content": RETRY_PROMPT.format(doc=doc, q=question, prev=prev)}],
                          task_type="rewrite", max_tokens=400, fallback="")
    return (out or "").strip()


def gen_qa_pairs(doc: str) -> list[tuple[str, str]]:
    out = call_llm_router([{"role": "user", "content": QA_GEN_PROMPT.format(doc=doc)}],
                          task_type="rewrite", max_tokens=700, fallback="")
    pairs = []
    for m in re.finditer(r"Q\d[:：]\s*(.+?)\s*\nA\d[:：]\s*(.+?)(?=\nQ\d[:：]|$)",
                         out or "", re.S):
        q, a = m.group(1).strip(), m.group(2).strip()
        if q and a:
            pairs.append((q, a))
    return pairs[:2]


def insert_case(cur, db, question, expect_doc, category, gt, answerable=1):
    cur.execute("SELECT id FROM eval_cases WHERE question = %s", (question,))
    if cur.fetchone():
        return "skip"
    cur.execute(
        """INSERT INTO eval_cases (question, expect_doc, category, is_answerable, is_active, ground_truth)
           VALUES (%s, %s, %s, %s, 1, %s)""",
        (question, expect_doc, category, answerable, gt),
    )
    case_id = cur.lastrowid
    if answerable and expect_doc:
        cur.execute(
            "INSERT INTO eval_case_docs (case_id, doc_filename, grade) VALUES (%s, %s, 1)",
            (case_id, expect_doc),
        )
    db.commit()
    return "new"


def main():
    db = get_db()
    stats = {"new": 0, "skip": 0, "failed": 0}
    try:
        with db.cursor() as cur:
            # 1) 新格式文档每篇 2 题（Q+GT 生成 → 滑窗验证 → 重试 1 次）
            for filename, category in DOC_CATEGORY.items():
                doc = primary_text(cur, filename)
                if len(doc) < 100:
                    print(f"[skip-empty] {filename}")
                    continue
                pairs = gen_qa_pairs(doc)
                if not pairs:
                    print(f"[gen-fail] {filename} 未产出问答对")
                    stats["failed"] += 1
                    continue
                for q, a in pairs:
                    cov = coverage(a, doc)
                    if cov < MIN_COVER:
                        a2 = gen_gt_retry(doc, q, a)
                        cov2 = coverage(a2, doc)
                        if cov2 >= cov:
                            a, cov = a2, cov2
                    if cov < MIN_COVER:
                        print(f"[low-cov {cov}] {filename} | {q[:24]}")
                        stats["failed"] += 1
                        continue
                    r = insert_case(cur, db, q, filename, category, a)
                    stats[r] += 1
                    print(f"[{r} {cov}] {filename} | {q[:30]}")

            # 2) 口语化正例
            for q, filename, category in COLLOQUIAL:
                doc = primary_text(cur, filename)
                gt = gen_gt(doc, q)
                cov = coverage(gt, doc)
                if cov < MIN_COVER:
                    gt2 = gen_gt_retry(doc, q, gt)
                    if coverage(gt2, doc) >= cov:
                        gt, cov = gt2, coverage(gt2, doc)
                if cov < MIN_COVER:
                    print(f"[low-cov {cov}] colloquial | {q[:24]}")
                    stats["failed"] += 1
                    continue
                r = insert_case(cur, db, q, filename, category, gt)
                stats[r] += 1
                print(f"[{r} {cov}] colloquial | {q[:30]}")

            # 3) 不可回答负例（expect_doc=NULL, is_answerable=0）
            for q in NEGATIVES:
                r = insert_case(cur, db, q, None, "unanswerable",
                                "（语料中无相关内容，预期拒答）", answerable=0)
                stats[r] += 1
                print(f"[{r}] negative | {q[:30]}")
    finally:
        db.close()

    print(f"\n完成 new={stats['new']} skip={stats['skip']} failed={stats['failed']}")
    return 0 if stats["failed"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
