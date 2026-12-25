"""文本切片服务
口径：450 字/块、overlap 80（≤ bge-reranker 512 token 窗口，避免块尾被精排截断）、
>1600 字先语义切分（句余弦 percentile95 断点）、每块加【文档名】breadcrumb 前缀。
数据流：全文 → (语义切分?) → RecursiveCharacterTextSplitter(450/80) → 加 breadcrumb → 过滤短块
数据形状：split_text('……', filename='考勤与请休假细则.md') → ['【考勤与请休假细则.md】第一条 ……', ...]
"""
import re
from langchain_text_splitters import RecursiveCharacterTextSplitter

# 块长上限 = bge-reranker-base 的 512 token 窗口（中文≈1字/token，留 breadcrumb 余量）：
# 进销存的 800 字会让块尾内容被精排截断（实测 WiFi 段落不可见 → 全场低分被阈值滤掉），
# 所以取 450——比初版 350 信息密度更高，且整块都在精排窗口内。
MAX_CHUNK_CHARS = 450
CHUNK_OVERLAP = 80
SEMANTIC_THRESHOLD = 1600    # 超过先语义切分，再对每段做定长切
BREAKPOINT_PERCENTILE = 95    # 相邻句余弦距离 percentile 断点（同 langchain SemanticChunker）

splitter = RecursiveCharacterTextSplitter(
    chunk_size=MAX_CHUNK_CHARS,
    chunk_overlap=CHUNK_OVERLAP,
    separators=[
        "\n## ", "\n### ", "\n#### ",  # 按标题层级切
        "\n\n",  # 按段落切
        "\n",  # 按行切
        "。", "！", "？",  # 按中文句号切
        ".", "!", "?",  # 按英文句号切
        " ",  # 按空格切
    ],
    length_function=len,
)

_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;])")


def _hard_split(text: str, size: int = MAX_CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    out, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        out.append(text[start:end])
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return out


def _cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


def semantic_split(text: str) -> list[str]:
    """语义分块：句子 → 相邻句余弦距离 → percentile 断点切分（进销存同口径）"""
    if len(text) <= SEMANTIC_THRESHOLD:
        return [text]
    sentences = [s.strip() for s in _SENT_SPLIT.split(text) if s and s.strip()]
    if len(sentences) < 3:
        return _hard_split(text)
    from app.services.knowledge_base.embedding import embed_texts
    vecs = embed_texts(sentences)
    dists = [_cosine(vecs[i], vecs[i + 1]) for i in range(len(vecs) - 1)]
    if not dists:
        return _hard_split(text)
    ordered = sorted(dists)
    idx = min(int(len(ordered) * BREAKPOINT_PERCENTILE / 100.0), len(ordered) - 1)
    threshold = ordered[idx]
    pieces, buf = [], ""
    for i, s in enumerate(sentences):
        buf = (buf + s) if buf else s
        if i < len(dists) and dists[i] >= threshold:
            pieces.append(buf)
            buf = ""
    if buf:
        pieces.append(buf)
    out: list[str] = []
    for p in pieces:
        out.extend(_hard_split(p) if len(p) > MAX_CHUNK_CHARS else [p])
    return out or [text]


def split_text(text: str, filename: str = None) -> list[str]:
    """智能切片：语义切分（大段）→ 450/80 定长 → breadcrumb → 过滤短块"""
    if len(text) > SEMANTIC_THRESHOLD:
        segments = semantic_split(text)
        chunks: list[str] = []
        for seg in segments:
            chunks.extend(splitter.split_text(seg) if len(seg) > MAX_CHUNK_CHARS else [seg])
    else:
        chunks = splitter.split_text(text)

    prefix = f"【{filename}】" if filename else ""
    out = []
    for c in chunks:
        c = c.strip()
        if len(c) < 30:
            continue
        # breadcrumb：让每个切片自带来源，检索/生成两侧都能看到出处
        if prefix and not c.startswith(prefix):
            c = prefix + c
        out.append(c)
    return out
