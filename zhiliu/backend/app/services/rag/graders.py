"""RAG 评分器三件套 + 查询精化改写（桌面 RAG_PROJECT/graph2 移植）

功能：
  ① grade_documents   —— 检索片段与问题的相关性批量二元评（过滤错召回）
  ② grade_hallucination —— 生成内容是否基于给定资料（not supported → 重试/拦截）
  ③ grade_answer      —— 回答是否解决了问题（not useful → transform 重检索）
  ④ transform_query   —— 把口语问题精化成检索式（graph2 的 transform_query 节点）
数据流向：kb_gate/faq_agent 的 RAG 循环 → 本模块 → call_llm(task_type=intent, fast 档, yes/no)
数据形状：docs=[{content, metadata...}] 过滤后原样返回；评分为 bool（True=过）
与参考实现的差异：
  - graph2 逐块单发 yes/no（5 块 = 5 次调用）→ 我们一次批量问（1 次调用），省时省 token
  - 评分开异常按「不拦」处理（fail-open）：评分器挂了不能把检索结果全判死
出处：桌面 RAG_PROJECT graph2（grade_documents / hallucination / answer / transform 四链）。
"""
from app.services.chat.chat import call_llm
from app.services.observability.trace_context import trace_log


def _binary(text: str, default: bool = False) -> bool:
    """yes/no 解析：否定优先（'no' 出现即 False），防和稀泥。"""
    t = (text or "").strip().lower()
    if "no" in t:
        return False
    if "yes" in t:
        return True
    return default


def grade_documents(question: str, docs: list) -> list:
    """批量相关评：一次 LLM 调用判断每个片段 yes/no，只留相关的。解析失败 → 原样放行（fail-open）。"""
    if not docs:
        return docs
    blocks = "\n\n".join(
        f"[{i + 1}] {(d.get('content') or '')[:400]}" for i, d in enumerate(docs)
    )
    prompt = (
        "你是检索过滤器。判断下面每个片段是否与用户问题相关（包含可回答问题的关键信息才算相关）。"
        "严格只输出一行，用空格分隔的 yes/no 列表，数量与片段一致。\n"
        f"用户问题：{question}\n\n片段：\n{blocks}\n\n判断："
    )
    try:
        # max_tokens 别抠：实测 mimo fast 档 36 会吐空串、128 才稳（2026-12-14 踩坑）
        resp = None
        for attempt in range(2):  # 空响应/数量不符重试一次（链路里偶发，直调复现不了）
            resp = call_llm([{"role": "user", "content": prompt}],
                            max_tokens=128, task_type="intent")
            tokens = (resp or "").lower().replace(",", " ").split()
            if len(tokens) == len(docs):
                break
        else:
            raise ValueError(
                f"grade token 数 {len(tokens)} != 片段数 {len(docs)}, resp={str(resp)[:60]!r}")
        kept = [d for d, t in zip(docs, tokens) if t.startswith("y")]
        trace_log("grade_documents", kept=len(kept), total=len(docs))
        return kept
    except Exception as e:
        trace_log("grade_documents", error=str(e)[:140], kept=len(docs))
        return docs  # 评分器异常不拦截（fail-open）


def grade_hallucination(documents: str, generation: str) -> bool:
    """幻觉评：回答是否基于资料（True=支持）。异常 → True（fail-open，交给答非所问评兜底）。"""
    prompt = (
        "你是幻觉检测器。只回答 yes 或 no。\n"
        f"资料：\n{(documents or '')[:1500]}\n\n"
        f"生成内容：\n{(generation or '')[:800]}\n\n"
        "生成内容是否完全基于资料、没有编造资料外的关键事实？"
    )
    try:
        resp = call_llm([{"role": "user", "content": prompt}],
                        max_tokens=8, task_type="intent")
        ok = _binary(resp, default=True)
        trace_log("grade_hallucination", supported=ok)
        return ok
    except Exception as e:
        trace_log("grade_hallucination", error=str(e)[:80])
        return True


def grade_answer(question: str, generation: str) -> bool:
    """答非所问评：回答是否解决了问题（True=有用）。异常 → True（fail-open）。"""
    prompt = (
        "你是回答质量评估器。只回答 yes 或 no。\n"
        f"用户问题：{question}\n\n"
        f"生成回答：\n{(generation or '')[:800]}\n\n"
        "该回答是否切题、解决了用户的问题？"
    )
    try:
        resp = call_llm([{"role": "user", "content": prompt}],
                        max_tokens=8, task_type="intent")
        ok = _binary(resp, default=True)
        trace_log("grade_answer", useful=ok)
        return ok
    except Exception as e:
        trace_log("grade_answer", error=str(e)[:80])
        return True


def transform_query(question: str) -> str:
    """精确化改写：口语问题 → 检索式（graph2 transform_query 节点）。失败返回原问题。"""
    prompt = (
        "把下面的口语问题改写成更适合知识库检索的精确查询：保留实体与关键术语，"
        "去掉寒暄与代词，只输出改写后的一句话。\n"
        f"问题：{question}\n改写："
    )
    try:
        out = call_llm([{"role": "user", "content": prompt}],
                       max_tokens=80, task_type="rewrite")
        out = (out or "").strip()
        trace_log("transform_query", rewritten=bool(out))
        return out or question
    except Exception:
        return question
