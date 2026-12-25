"""
文档解析服务
功能：按格式分流解析，常用格式走专用库（快），复杂格式走 Unstructured（全）。
"""
import os
from io import BytesIO


def parse_file(filename: str, content: bytes) -> str:
    # 按扩展名分流：常见格式用轻量专用库，冷门格式兜底给 Unstructured
    ext = os.path.splitext(filename)[1].lower()
    if ext == ".pdf":
        return _parse_pdf(content)
    elif ext == ".docx":
        return _parse_docx(content)
    elif ext == ".xlsx":
        return _parse_xlsx(content)
    elif ext == ".pptx":
        return _parse_pptx(content)
    elif ext == ".csv":
        return _parse_csv(content)
    elif ext in (".txt", ".md"):
        return content.decode("utf-8", errors="ignore")  # 纯文本直接解码，坏字节跳过
    elif ext == ".html":
        return _parse_html(content)
    else:
        return _parse_unstructured(filename, content)

def _parse_pdf(content: bytes) -> str:
    import fitz  # PyMuPDF，解析快
    doc = fitz.open(stream=content, filetype="pdf")
    texts = [page.get_text().strip() for page in doc]
    doc.close()
    # 扫描页判定：单页 <20 字 → rapidocr 逐页 OCR（进销存同口径，最多前 3 页防卡死）
    scanned = [i for i, t in enumerate(texts) if len(t) < 20]
    if scanned:
        doc = fitz.open(stream=content, filetype="pdf")
        try:
            from rapidocr_onnxruntime import RapidOCR
            ocr = RapidOCR()
            for i in scanned[:3]:
                if i >= len(doc):
                    break
                pix = doc[i].get_pixmap(dpi=200)
                import numpy as np
                img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                if pix.n == 4:  # RGBA → RGB
                    img = img[:, :, :3]
                result, _ = ocr(img)
                if result:
                    texts[i] = "\n".join(line[1] for line in result)
        except Exception:
            pass  # OCR 不可用就保留原样，由 <50 字兜底接管
        finally:
            doc.close()
    body = "\n\n".join(t for t in texts if t)
    if len(body) < 50:
        return _parse_unstructured("dummy.pdf", content)  # 兜底（可能走 OCR 路线）
    return body  # 每页之间空行隔开，保留页边界

def _parse_docx(content: bytes) -> str:
    from docx import Document
    doc = Document(BytesIO(content))
    return "\n\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())


def _parse_xlsx(content: bytes) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(BytesIO(content), read_only=True, data_only=True)
    texts = []
    for sheet in wb:
        for row in sheet.iter_rows(values_only=True):
            line = " | ".join(str(c) for c in row if c is not None)
            if line.strip():
                texts.append(line)
    wb.close()
    return "\n".join(texts)


def _parse_csv(content: bytes) -> str:
    import csv
    reader = csv.reader(content.decode("utf-8", errors="ignore").splitlines())
    return "\n".join(" | ".join(row) for row in reader if any(row))


def _parse_pptx(content: bytes) -> str:
    from pptx import Presentation
    prs = Presentation(BytesIO(content))
    slides = []
    for i, slide in enumerate(prs.slides, 1):
        parts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                t = shape.text_frame.text.strip()
                if t:
                    parts.append(t)
            if shape.has_table:
                for row in shape.table.rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells))
        if parts:
            slides.append(f"【第{i}页】\n" + "\n".join(parts))
    return "\n\n".join(slides)


def _parse_html(content: bytes) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(content.decode("utf-8", errors="ignore"), "html.parser")
    return soup.get_text(separator="\n", strip=True)


def _parse_unstructured(filename: str, content: bytes) -> str:
    from unstructured.partition.auto import partition
    elements = partition(file=BytesIO(content), metadata_filename=filename, strategy="fast")
    return "\n\n".join(str(el) for el in elements if str(el).strip())