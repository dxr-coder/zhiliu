# 功能：评测集 GT 校验与生成（对齐进销存 gen_eval_v2 的原文滑门口径）
# 数据流向：eval_cases.ground_truth + documents/document_chunks（主文档全文）
#           --generate: 严格摘录原文生成参考答案（带覆盖率反馈重试）
#           --fix: 重生成覆盖率不达标的 GT（改写型 → 摘录型）
#           --check: 8字滑窗(step=4)≥50% 命中校验
# 数据形状：报告 {total_positive, has_gt, passed, alignment_rate, fails:[{id, coverage}]}
# 用法：
#   python scripts/eval_gt_check.py --generate --check   # 生成缺的 + 全量校验
#   python scripts/eval_gt_check.py --fix --check        # 修复低质量 GT + 校验
#   python scripts/eval_gt_check.py --check              # 只校验
# 退出码：0=对齐 2=有不达标 3=尚无GT
import argparse
import json
import os
import sys

# 与 main.py 同款：先加载 .env（DB 密码/API key），再 import app
from dotenv import load_dotenv
load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import get_db  # noqa: E402
from app.services.quality.eval import _ensure_gt_column  # noqa: E402

WINDOW = 8       # 滑窗长度（进销存口径）
STEP = 4         # 窗口步进
MIN_COVER = 0.5  # 命中率下限

GEN_PROMPT = (
    "从【文档原文】中为【问题】写标准参考答案。硬性要求：\n"
    "1. **逐字摘录原文原句**（可跨句拼接），禁止改写/概括/换说法——"
    "答案必须能在原文里一字不差找到；\n"
    "2. 不引入原文没有的数字或条款；1~3 句，直接给答案不要解释。\n"
    "【文档原文】\n{doc}\n\n【问题】{q}\n\n参考答案："
)

RETRY_PROMPT = (
    "你上一版答案没有逐字出现在原文里（你改写了）。重写要求：\n"
    "**逐字摘录**包含答案的原句，禁止任何改写。\n"
    "上一版：{prev}\n\n【文档原文】\n{doc}\n\n【问题】{q}\n\n参考答案："
)


def primary_doc_text(cur, filename: str) -> str:
    """主文档全文：is_latest 版本的所有切片按序拼接"""
    cur.execute("""SELECT c.content FROM document_chunks c
                   JOIN documents d ON d.id = c.document_id
                   WHERE d.filename = %s AND d.is_latest = 1
                   ORDER BY c.chunk_index""", (filename,))
    # 去掉每块头部的【文件名】breadcrumb（切分层加的检索辅助前缀），
# 否则它会插进跨块 GT 句子中间，污染 8 字滑窗对齐
    import re
    parts = []
    for r in cur.fetchall():
        parts.append(re.sub(r"^【[^】]+】", "", r["content"] or ""))
    return "\n".join(parts)


def coverage(gt: str, text: str) -> float:
    """GT 的 8 字滑窗在原文中的命中率（0~1）；GT≤8 字退化为子串判断"""
    gt = (gt or "").strip()
    if not gt or not text:
        return 0.0
    if len(gt) <= WINDOW:
        return 1.0 if gt in text else 0.0
    windows = [gt[i:i + WINDOW] for i in range(0, len(gt) - WINDOW + 1, STEP)]
    if not windows:
        return 1.0 if gt in text else 0.0
    hit = sum(1 for w in windows if w in text)
    return round(hit / len(windows), 4)


def load_cases(cur):
    _ensure_gt_column(cur)
    cur.execute("""SELECT id, question, expect_doc, category, is_answerable, ground_truth
                   FROM eval_cases WHERE is_active = 1 AND is_answerable = 1 ORDER BY id""")
    return cur.fetchall()


def _gen_one(call_llm, doc_text: str, question: str):
    """生成一条 GT：首次严格摘录 → 覆盖率不过 → 带反馈重试一次（两次取达标者，否则返回最后一版）"""
    gt = call_llm([{"role": "user",
                    "content": GEN_PROMPT.format(doc=doc_text[:3000], q=question)}],
                  max_tokens=300, fallback="", task_type="answer")
    gt = (gt or "").strip()
    if not gt:
        return ""
    if coverage(gt, doc_text) >= MIN_COVER:
        return gt
    retry = call_llm([{"role": "user",
                       "content": RETRY_PROMPT.format(prev=gt[:200],
                                                      doc=doc_text[:3000], q=question)}],
                     max_tokens=300, fallback="", task_type="answer")
    retry = (retry or "").strip()
    if retry and coverage(retry, doc_text) >= MIN_COVER:
        return retry
    return gt


def do_generate(cur, cases) -> int:
    """为缺 GT 的正例生成参考答案"""
    from app.services.chat.chat import call_llm
    filled = 0
    missing = [c for c in cases if not (c["ground_truth"] or "").strip()]
    print(f"[generate] 缺 GT 正例 {len(missing)} 条", flush=True)
    for i, c in enumerate(missing, 1):
        if not c["expect_doc"]:
            print(f"  [{i}] #{c['id']} 无主文档，跳过")
            continue
        doc_text = primary_doc_text(cur, c["expect_doc"])
        if not doc_text:
            print(f"  [{i}] #{c['id']} 主文档 {c['expect_doc']} 无切片，跳过")
            continue
        gt = _gen_one(call_llm, doc_text, c["question"])
        if not gt:
            print(f"  [{i}] #{c['id']} LLM 返回空，跳过")
            continue
        cur.execute("UPDATE eval_cases SET ground_truth = %s WHERE id = %s",
                    (gt[:1000], c["id"]))
        filled += 1
        print(f"  [{i}/{len(missing)}] #{c['id']} GT({len(gt)}字): {gt[:60]}", flush=True)
    return filled


def do_fix(cur, cases) -> int:
    """重生成覆盖率不达标的 GT（改写型 → 严格摘录型）"""
    from app.services.chat.chat import call_llm
    bad = []
    for c in cases:
        gt = (c["ground_truth"] or "").strip()
        if not gt or not c["expect_doc"]:
            continue
        text = primary_doc_text(cur, c["expect_doc"])
        if coverage(gt, text) < MIN_COVER:
            bad.append((c, text))
    print(f"[fix] 覆盖率不达标 {len(bad)} 条，严格摘录重生成", flush=True)
    fixed = 0
    for i, (c, text) in enumerate(bad, 1):
        gt = _gen_one(call_llm, text, c["question"])
        if not gt:
            continue
        cur.execute("UPDATE eval_cases SET ground_truth = %s WHERE id = %s",
                    (gt[:1000], c["id"]))
        fixed += 1
        print(f"  [{i}/{len(bad)}] #{c['id']} → {gt[:60]}", flush=True)
    return fixed


def do_check(cur, cases) -> dict:
    fails, has_gt = [], 0
    for c in cases:
        gt = (c["ground_truth"] or "").strip()
        if not gt:
            continue
        has_gt += 1
        text = primary_doc_text(cur, c["expect_doc"]) if c["expect_doc"] else ""
        cov = coverage(gt, text)
        if cov < MIN_COVER:
            fails.append({"id": c["id"], "question": c["question"][:40],
                          "coverage": cov, "gt": gt[:60]})
    return {
        "total_positive": len(cases),
        "has_gt": has_gt,
        "passed": has_gt - len(fails),
        "fails": fails,
        "alignment_rate": round((has_gt - len(fails)) / has_gt, 4) if has_gt else None,
        "rule": f"{WINDOW}字滑窗(step={STEP}) 命中率 ≥ {MIN_COVER}",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--generate", action="store_true", help="为缺 GT 的正例生成参考答案")
    ap.add_argument("--check", action="store_true", help="校验 GT 与原文对齐率")
    ap.add_argument("--fix", action="store_true", help="重生成覆盖率不达标的 GT")
    args = ap.parse_args()
    if not (args.generate or args.check or args.fix):
        args.generate = args.check = True

    db = get_db()
    try:
        with db.cursor() as cur:
            cases = load_cases(cur)
            print(f"[load] 启用中正例 {len(cases)} 条")
            if args.generate:
                n = do_generate(cur, cases)
                db.commit()
                print(f"[generate] 回填 {n} 条")
                cases = load_cases(cur)
            if args.fix:
                n = do_fix(cur, cases)
                db.commit()
                print(f"[fix] 重生成 {n} 条")
                cases = load_cases(cur)
            if args.check:
                report = do_check(cur, cases)
                print("\n===== GT 对齐报告 =====")
                print(json.dumps(report, ensure_ascii=False, indent=1))
                if report["fails"]:
                    print(f"\n{len(report['fails'])} 条未达 {MIN_COVER}——"
                          f"再跑 --fix，或人工修 GT / 检查主文档是否换版")
                    return 2
                if not report["has_gt"]:
                    print("\n尚无 GT（先跑 --generate）")
                    return 3
                print("\n全部对齐 ✓")
                return 0
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
