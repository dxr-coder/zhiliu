"""FAQ Agent + KB 先行（含 graph2 评分闭环）

功能：
  kb_gate —— 知识库先行：命中走评分闭环回答；没命中打 kb_missed 交给路由
  faq_agent —— KB 没接住且路由判 faq → 检索起步进评分闭环（空料自然落 web 兜底）
  评分闭环（桌面 RAG_PROJECT/graph2 移植）：
    检索 → 批量相关评 →(空则) transform×≤2 重检索 →(仍空) web 兜底
    → 生成 → 幻觉评(不过→重生成×1→仍不过→固定话术拦截)
    → 答非所问评(不过→transform→重检索→重生成 一轮)
数据流向：LangGraph 节点 state → hybrid_search/web_search → graders → call_llm → 节点返回 dict
数据形状：返回 {response, agent_name, source(kb/web/none), citations[{index,document_name}], sent_citations[{sent,document_name}], kb_missed}
网搜口径：进销存同款——网搜有据作答跳过幻觉评（只过答非所问评记录），凭空编造才算 fail。
"""
import time

from app.services.chat.stream_ctx import answer_llm, emit_correction, stream_meta
from app.services.observability.trace_context import trace_log
from app.services.rag.graders import (
    grade_answer,
    grade_documents,
    grade_hallucination,
    transform_query,
)
from app.services.rag.retriever import hybrid_search
from app.services.rag.web_search import web_search

CORRECTION = "生成内容未通过忠实性校验，请换个问法。"
NO_DATA = "暂无相关资料，建议创建工单联系人工客服。"


# ---------- 生成底座 ----------

def _tone_hint(sentiment: str) -> str:
    if sentiment == "negative":
        return "用户情绪不满，请用耐心、安抚的语气回答。"
    if sentiment == "positive":
        return "用户态度友好，可以轻松一些。"
    return ""


def _kb_generate(question: str, messages: list, sentiment: str, docs: list) -> str:
    """基于 KB 片段生成（带引用编号约定）。"""
    context_parts, _ = _pack_context(docs)
    system = f"""你是知流 AI 智能客服。请根据参考资料准确回答用户问题。
{_tone_hint(sentiment)}

回答要求：
1. **只回答参考资料里明确写了的内容**——资料没写的必须回答「资料中未找到相关信息，建议联系人工客服」，
   禁止推断、估算或用常识补全；数字、金额、线路、时限、标准尤其禁止编造（宁可说查不到，不可编）
2. 回答末尾标注引用来源，格式：来源：[1] [2]（只标注实际用到的编号）
3. 没有参考资料时不标注

参考资料：
{context_parts}"""
    chat_messages = [{"role": "system", "content": system}]
    chat_messages.extend(messages[-10:])
    chat_messages.append({"role": "user", "content": question})
    t0 = time.time()
    out = answer_llm(chat_messages, max_tokens=4096,
                     fallback="抱歉，知识库暂时无法访问，建议您联系人工客服。")
    trace_log("llm_call", elapsed=round(time.time() - t0, 2), source="kb")
    return out


def _web_generate(question: str, messages: list, sentiment: str, context: str) -> str:
    """基于网搜上下文生成（口径同 KB，来源标 web）。"""
    system = f"""你是知流 AI 智能客服。请根据参考资料准确回答用户问题。
{_tone_hint(sentiment)}

回答要求：
1. **只回答参考资料里明确写了的内容**——资料没写的必须回答「资料中未找到相关信息」，
   禁止推断、估算或用常识补全；数字、金额、线路、时限、标准尤其禁止编造（宁可说查不到，不可编）
2. 回答末尾标注引用来源，格式：来源：[1]（只标注实际用到的编号）
3. 没有参考资料时不标注

参考资料：
{context}"""
    chat_messages = [{"role": "system", "content": system}]
    chat_messages.extend(messages[-10:])
    chat_messages.append({"role": "user", "content": question})
    t0 = time.time()
    out = answer_llm(chat_messages, max_tokens=4096,
                     fallback="抱歉，暂时无法回答，建议您联系人工客服。")
    trace_log("llm_call", elapsed=round(time.time() - t0, 2), source="web")
    return out


def _pack_context(docs: list) -> tuple:
    """片段 → 上下文文本 + 引用清单（与旧 _answer_with_context 的引用形状兼容）。"""
    parts, citations = [], []
    for i, d in enumerate(docs, 1):
        doc_name = d.get("metadata", {}).get("document_name", "未知文档")
        parts.append(f"[{i}] （来源：{doc_name}）\n{d.get('content', '')}")
        citations.append({"index": i, "document_name": doc_name})
    return "\n\n".join(parts), citations


# ---------- 句级溯源（进销存 service.py 同口径） ----------

import re as _re

_SENT_SPLIT = _re.compile(r"(?<=[。！？!?；;])")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text) if s and len(s.strip()) >= 6]


def _sent_match(sent: str, anchor: str) -> float:
    """句子与锚点块匹配度：数字全中=1.0，否则 4-gram 重叠率"""
    nums_s = set(_re.findall(r"\d+", sent))
    nums_a = set(_re.findall(r"\d+", anchor))
    if nums_s and nums_s <= nums_a:
        return 1.0
    ga = {sent[i:i + 4] for i in range(max(0, len(sent) - 3))}
    gb = {anchor[i:i + 4] for i in range(max(0, len(anchor) - 3))}
    if not ga:
        return 0.0
    return len(ga & gb) / len(ga)


def _sent_citations(answer: str, docs: list) -> list[dict]:
    """答案每句与命中块匹配 → 归属 document_name；独立字段，不污染 answer 正文"""
    if not answer or not docs:
        return []
    anchors = []
    for d in docs:
        t = (d.get("content") or "")[:200]
        if t:
            anchors.append((d.get("metadata", {}).get("document_name", ""), t))
    out = []
    for sent in _sentences(answer):
        best_name, best_sim = "", 0.0
        for name, anchor in anchors:
            sim = _sent_match(sent, anchor)
            if sim > best_sim:
                best_name, best_sim = name, sim
        if best_sim >= 0.35 and best_name:
            out.append({"sent": sent[:80], "document_name": best_name})
    return out


# ---------- 评分闭环（graph2 主循环，有界版） ----------

def _rag_loop(question: str, messages: list, sentiment: str, docs: list) -> dict:
    """
    graph2 循环（硬上限：transform×2、幻觉重生成×1、答非所问重试×1——防参考实现可能的死循环）。
    docs 为空且 transform 用尽 → web 兜底。
    """
    transforms = 0

    # ① 批量相关评
    docs = grade_documents(question, docs)

    # ② 空 → 精化改写重检索 ≤2
    while not docs and transforms < 2:
        transforms += 1
        q2 = transform_query(question)
        docs = grade_documents(q2, hybrid_search(q2, top_k=5))

    # ③ 仍空 → web 兜底（graph2 decide_to_generate 的 web_search 边）
    if not docs:
        return _web_fallback(question, messages, sentiment)

    # ④ 生成（首次生成前填 meta：agent/source/citations 此刻已知）
    _, citations = _pack_context(docs)
    stream_meta(agent_name="faq", source="kb", citations=citations)
    streamed = answer = _kb_generate(question, messages, sentiment, docs)
    ctx, citations = _pack_context(docs)

    # ⑤ 幻觉评：不过 → 重生成 ×1 → 仍不过 → 固定话术拦截
    if not grade_hallucination(ctx, answer):
        trace_log("rag_loop", retry="hallucination")
        answer = _kb_generate(question, messages, sentiment, docs)
        if not grade_hallucination(ctx, answer):
            trace_log("rag_loop", correction="hallucination")
            emit_correction(CORRECTION)
            return {"response": CORRECTION, "agent_name": "faq", "source": "kb",
                    "citations": [], "kb_missed": False, "corrected": True}

    # ⑥ 答非所问评：不过 → transform → 重检索 → 重生成（一轮）
    if not grade_answer(question, answer) and transforms < 2:
        transforms += 1
        trace_log("rag_loop", retry="answer")
        q2 = transform_query(question)
        docs2 = grade_documents(q2, hybrid_search(q2, top_k=5))
        if docs2:
            answer = _kb_generate(q2, messages, sentiment, docs2)
            ctx, citations = _pack_context(docs2)
            docs = docs2  # 换料后句级溯源归属新块（否则 sent_citations 挂旧文档）
            # 换料重生成后必须重过幻觉评
            if not grade_hallucination(ctx, answer):
                answer2 = _kb_generate(q2, messages, sentiment, docs2)
                if not grade_hallucination(ctx, answer2):
                    trace_log("rag_loop", correction="hallucination_retry")
                    emit_correction(CORRECTION)
                    return {"response": CORRECTION, "agent_name": "faq", "source": "kb",
                            "citations": [], "kb_missed": False, "corrected": True}
                answer = answer2

    # 流式只吐了首段；评分重试换过答案 → correction 让前端整段替换
    if answer != streamed:
        emit_correction(answer)
    # 句级溯源（进销存口径）：答案每句与命中块匹配 → 归属文档；独立字段不污染正文
    return {"response": answer, "agent_name": "faq", "source": "kb",
            "citations": citations, "kb_missed": False,
            "sent_citations": _sent_citations(answer, docs)}


def _web_fallback(question: str, messages: list, sentiment: str) -> dict:
    """web_search 兜底：网搜有据作答，跳过幻觉评（进销存口径），答非所问评只记录不拦截。"""
    t0 = time.time()
    results = web_search(question)
    trace_log("web_search", elapsed=round(time.time() - t0, 2), hits=len(results or []))
    if not results:
        return {"response": NO_DATA, "agent_name": "faq", "source": "none",
                "citations": [], "kb_missed": False}
    context = "\n\n".join(f"【{r['title']}】{r['content']}" for r in results)
    stream_meta(agent_name="faq", source="web", citations=[])
    answer = _web_generate(question, messages, sentiment, context)
    grade_answer(question, answer)  # 仅 trace 记录，网搜路径不拦截
    return {"response": answer, "agent_name": "faq", "source": "web",
            "citations": [], "kb_missed": False}


# ---------- 图节点 ----------

def faq_agent(state: dict) -> dict:
    """KB 先行没接住、路由又判 faq → 检索起步进评分闭环（空料自然落 web 兜底）。"""
    user_message = state["user_message"]
    messages = state["messages"]
    sentiment = state["sentiment"]
    docs = hybrid_search(user_message, top_k=5, expand=True)
    return _rag_loop(user_message, messages, sentiment, docs)


DATA_KEYWORDS = ["我的", "还剩", "剩余", "余额", "查一下", "查询", "帮我查", "进度", "到账",
                 "帮我订", "预订", "预约", "帮我申请", "帮我提交", "帮我取消", "帮我创建"]
# 强意图词（与 router 的 asset/stats/change 关键词保持同步）：这些问的是操作/统计/变更，
# 不该被 KB 先行截胡——放行给路由找对应专项 Agent（否则统计类问题会被弱相关文档劫持）
ROUTE_INTENT_KEYWORDS = [
    "资产", "领用", "申领", "归还", "报修", "在库", "SN", "台账",
    "工单量", "负载", "SLA", "达成率", "大盘", "概况", "统计", "CSAT", "破线",
    "变更", "上线", "回滚", "发布窗口", "停机", "割接",
]
KB_HIT_THRESHOLD = 0.4  # 真命中实测 0.46+，0.5 会误杀；低于 0.4 基本是不相关


def kb_gate(state: dict) -> dict:
    """知识库先行：命中走评分闭环；没命中打 kb_missed 标记，交给后面的路由。"""
    user_message = state["user_message"]
    messages = state["messages"]
    sentiment = state["sentiment"]
    # 放行关键词看改写前原文（rewrite 会洗掉"统计/变更"等意图词，改写后判断会误放行/误拦截）
    raw = state.get("raw_message") or user_message

    # 强数据词 / 强意图词直接放行，不查知识库
    if any(kw in raw for kw in DATA_KEYWORDS):
        return {"kb_missed": True}
    if any(kw in raw for kw in ROUTE_INTENT_KEYWORDS):
        return {"kb_missed": True}

    t0 = time.time()
    hits = hybrid_search(user_message, top_k=5, expand=True)
    trace_log("retrieve", elapsed=round(time.time() - t0, 2), hits=len(hits), gate=True)

    if not hits or hits[0].get("rerank_score", 0) < KB_HIT_THRESHOLD:
        return {"kb_missed": True}

    return _rag_loop(user_message, messages, sentiment, hits)
