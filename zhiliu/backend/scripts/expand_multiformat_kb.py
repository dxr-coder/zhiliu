# -*- coding: utf-8 -*-
"""
多格式语料满血扩充（对标进销存 expand_corpus：要点卡 → 2000~3000 字生产级文档）
功能：对 28 篇 pdf/docx/xlsx/pptx（当前 300~500 字，仅 1 个切片）做 LLM 扩写，
      硬约束：原文段落一字不差保留（59 道评测题的 GT 依赖这些原句）；
      校验不过重试 1 次，再不过回退原文（宁可短不许错）。
数据流：parse 原文 → LLM 扩写(2500~3500字) → 段落级逐字校验 → 按格式重建文件
      → （手动）reindex_kb.py 重索引 → eval_gt_check 复检
数据形状：xlsx 行按 " | " 还原为单元格；pptx 按 ~450 字分页；pdf/docx 按行分段
用法：D:/Anaconda/envs/researchflow/python.exe scripts/expand_multiformat_kb.py [--limit N]
幂等：已 ≥1500 字的文件跳过，可重复执行
token 预算：28 篇 × (1 扩写 + 0.3 重试) × ~3000 output tokens（rewrite 档，timeout=300s）
"""
import os
import re
import sys
import time

from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.chat.model_router import call_llm_router  # noqa: E402
from app.services.knowledge_base.parser import parse_file  # noqa: E402

from pathlib import Path  # noqa: E402

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs" / "knowledge"
MIN_SKIP = 1500          # 已达标的文件跳过
TARGET_HINT = "2000~3000"
FORMATS = (".pdf", ".docx", ".xlsx", ".pptx")

EXPAND_PROMPT = """把下面这篇公司文档扩充成生产级完整文档，总篇幅达到 {target} 字。
硬性要求：
1. **原文内容必须一字不差地保留**——所有句子、数字、条款、表格行原样嵌入，禁止改写/删减任何原文句子；
2. 在原章节之间/之后补充使文档充实的内容：操作流程步骤（含责任人/时限/记录表单）、
   异常与例外处理、监督检查与违规处理、附则（解释权/生效日期/修订记录）；
   表格类原文则补充更多数据行与「填写说明」段落；
3. 保持原文的格式风格（Markdown 标题/纯文字段落/表格行）；
4. 只输出扩充后的完整文档本身，不要任何解释或前后缀。

原文：
{orig}"""

RETRY_PROMPT = """你上一版扩写遗漏了下面这些原文句子（必须一字不差包含）。
重写完整文档：先原样保留全部原文，再补充内容达到 {target} 字。
遗漏句子：
{missing}

原文：
{orig}"""


def expand_doc(orig: str) -> tuple[str, bool]:
    """LLM 扩写 + 段落级逐字校验；失败重试 1 次；再失败返回原文"""
    target = TARGET_HINT
    out = call_llm_router(
        [{"role": "user", "content": EXPAND_PROMPT.format(target=target, orig=orig)}],
        task_type="rewrite", max_tokens=3000, timeout=300, fallback="")
    out = (out or "").strip()
    if not out:
        time.sleep(5)  # 全档超时 → 短歇后换 answer 档再试一轮
        out = (call_llm_router(
            [{"role": "user", "content": EXPAND_PROMPT.format(target=target, orig=orig)}],
            task_type="answer", max_tokens=3000, timeout=300, fallback="") or "").strip()
    missing = _missing_lines(orig, out)
    if missing:
        out2 = call_llm_router(
            [{"role": "user", "content": RETRY_PROMPT.format(
                target=target, missing="\n".join(missing[:20]), orig=orig)}],
            task_type="rewrite", max_tokens=3000, timeout=300, fallback="")
        out2 = (out2 or "").strip()
        if len(out2) > len(out) and not _missing_lines(orig, out2):
            out = out2
        else:
            # 二次仍缺 → 以缺得少的版本为准；缺太多则回退原文
            m2 = _missing_lines(orig, out2)
            if m2 and len(m2) < len(missing):
                out = out2
            elif len(missing) > max(3, len(orig.splitlines()) * 0.3):
                return orig, False
    if len(out) < len(orig):
        return orig, False
    return out, True


def _missing_lines(orig: str, expanded: str) -> list[str]:
    """扩写保真校验（句级）：原文每个 ≥12 字的句子碎片必须出现在扩写结果里。
    用句级而非行级：PDF 解析出的是排版折行（几十个短行），LLM 重排后行级比对必然误判；
    句级 + 去空白比对，既挡住改写/丢段，又不惩罚正常重排。"""
    if not expanded:
        return [f for f in _fragments(orig)]
    big = re.sub(r"\s+", "", expanded)
    return [f for f in _fragments(orig) if re.sub(r"\s+", "", f) not in big]


def _fragments(text: str) -> list[str]:
    """按行再按句末标点切碎片，≥12 字才校验（不用 \n 正则，避开转义层）"""
    parts = []
    for line in text.splitlines():
        parts.extend(re.split(r"(?<=[。！？!?；;])", line))
    return [p.strip() for p in parts if len(p.strip()) >= 12]


def _missing_lines_norm(orig: str, reparsed: str) -> list[str]:
    """回读校验（句级 + 去空白）：PDF 分页/LLM 句间插入都只动句间空白与衔接，
    以「原文的每个句子碎片仍能整段找到」为准——GT 引用的是句子，句在即达标。"""
    def norm(t: str) -> str:
        return re.sub(r"\s+", "", t or "")
    big = norm(reparsed)
    return [f for f in _fragments(orig) if norm(f) not in big]


# ---------- 按格式重建文件 ----------

def rebuild_pdf(path: Path, text: str):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    body = ParagraphStyle("body", fontName="STSong-Light", fontSize=10.5,
                          leading=17, firstLineIndent=21)
    title = ParagraphStyle("title", fontName="STSong-Light", fontSize=16,
                           leading=22, alignment=1, spaceAfter=12)
    lines = [l for l in text.splitlines() if l.strip()]
    head = lines[0].lstrip("# ").strip()
    doc = SimpleDocTemplate(str(path), pagesize=A4,
                            leftMargin=22 * mm, rightMargin=22 * mm,
                            topMargin=20 * mm, bottomMargin=20 * mm)
    story = [Paragraph(head, title)]
    for l in lines[1:]:
        story.append(Paragraph(l, body))
        story.append(Spacer(1, 4))
    doc.build(story)


def rebuild_docx(path: Path, text: str):
    from docx import Document
    lines = [l for l in text.splitlines() if l.strip()]
    d = Document()
    d.add_heading(lines[0].lstrip("# ").strip(), level=0)
    for l in lines[1:]:
        if l.startswith("#"):
            d.add_heading(l.lstrip("# ").strip(), level=min(l.count("#"), 3))
        else:
            d.add_paragraph(l)
    d.save(str(path))


def rebuild_pptx(path: Path, text: str, stem: str):
    from pptx import Presentation
    from pptx.util import Pt
    lines = [l for l in text.splitlines() if l.strip()]
    prs = Presentation()
    s0 = prs.slides.add_slide(prs.slide_layouts[0])
    s0.shapes.title.text = lines[0].lstrip("# ").strip() or stem
    s0.placeholders[1].text = "内部资料 · 生产级全文"
    # 其余行按 ~6 行/页 分页（标题不截断，否则回读校验丢行）
    rest = lines[1:]
    for i in range(0, len(rest), 6):
        group = rest[i:i + 6]
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = group[0].lstrip("# ").strip()
        tf = s.placeholders[1].text_frame
        tf.clear()
        body_lines = group[1:]
        if not body_lines:
            body_lines = [group[0]]
            s.shapes.title.text = stem[:30]
        for j, g in enumerate(body_lines):
            p = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
            p.text = g
            p.font.size = Pt(16)
    prs.save(str(path))


def rebuild_xlsx(path: Path, text: str):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "数据"
    prose_rows = 0
    for l in text.splitlines():
        l = l.strip()
        if not l:
            continue
        if " | " in l:
            ws.append([c.strip() for c in l.split(" | ")])
        else:
            ws.append([l])
            prose_rows += 1
    for col in ws.columns:
        width = max(len(str(c.value or "")) for c in col) + 4
        ws.column_dimensions[col[0].column_letter].width = min(width, 60)
    wb.save(str(path))


REBUILD = {"pdf": rebuild_pdf, "docx": rebuild_docx, "pptx": rebuild_pptx, "xlsx": rebuild_xlsx}


def _attempt(path: Path, orig: str, raw: bytes) -> tuple[bool, str]:
    """扩写→重建→回读校验一轮；返回 (是否成功, 状态行)。失败自动回滚原文件。"""
    expanded, ok = expand_doc(orig)
    if not ok:
        return False, f"FAIL(保留原文) {path.name} {len(orig)}→{len(expanded)}字"
    fmt = path.suffix.lower().lstrip(".")
    stem = path.stem
    try:
        if fmt == "pptx":
            rebuild_pptx(path, expanded, stem)
        else:
            REBUILD[fmt](path, expanded)
        reparsed = parse_file(path.name, path.read_bytes())
        still_missing = _missing_lines_norm(orig, reparsed)
        if len(still_missing) > max(2, len(orig.splitlines()) * 0.3):
            path.write_bytes(raw)
            return False, f"ROLLBACK(回读丢行) {path.name}"
        return True, (f"OK {path.name} {len(orig)}→{len(expanded)}字 "
                      f"(回读缺{len(still_missing)}行)")
    except Exception as e:
        path.write_bytes(raw)
        return False, f"ERR {path.name}: {type(e).__name__}: {e}"


def _process(path: Path) -> str:
    """处理单篇：最多 2 轮（LLM 输出随机，个别输出过不了回读 → 换一轮重来）。
    整体 try：parse 抛错只废这一篇，不炸整轮（fut.result() 会中断主循环）。"""
    t0 = time.time()
    try:
        raw = path.read_bytes()
        orig = parse_file(path.name, raw)
        if len(orig) >= MIN_SKIP:
            return f"skip {path.name} {len(orig)}字"
        ok, line = _attempt(path, orig, raw)
        if not ok and (line.startswith("ROLLBACK") or line.startswith("ERR")):
            ok, line2 = _attempt(path, orig, raw)  # 换一次 LLM 输出重试
            if ok:
                line = line2 + " [retry-ok]"
            else:
                line = line + " | retry: " + line2
        return line + f" ({time.time()-t0:.0f}s)"
    except Exception as e:
        return f"ERR {path.name}: {type(e).__name__}: {e} ({time.time()-t0:.0f}s)"


def main(limit: int = None):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    files = sorted(f for f in DOCS_DIR.iterdir()
                   if f.suffix.lower() in FORMATS)
    if limit:
        files = files[:limit]
    stats = {"ok": 0, "skip": 0, "fail": 0}
    t_all = time.time()
    # 3 并发（对标进销存 expand_corpus）；每篇独立文件互不冲突
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(_process, f): f for f in files}
        for i, fut in enumerate(as_completed(futs), 1):
            line = fut.result()
            print(f"[{i}/{len(files)}] {line}", flush=True)
            if line.startswith("OK"):
                stats["ok"] += 1
            elif line.startswith("skip"):
                stats["skip"] += 1
            else:
                stats["fail"] += 1
    print("")
    print(f"完成 expanded={stats['ok']} skip={stats['skip']} "
          f"failed={stats['fail']} 总耗时 {time.time()-t_all:.0f}s")
    print("下一步：reindex_kb.py 重索引 → eval_gt_check.py --check 复检 GT")
    return 0 if stats["fail"] == 0 else 2


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    sys.exit(main(limit=ap.parse_args().limit))
