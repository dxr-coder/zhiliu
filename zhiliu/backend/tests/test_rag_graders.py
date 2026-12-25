"""
RAG 评分闭环测试（P2-A：桌面 graph2 移植）

覆盖：① _binary 解析（否定优先）② grade_documents 过滤与 fail-open
      ③ _rag_loop 幻觉拦截 / 正常返回 / web 兜底
数据流：monkeypatch 打桩 call_llm 与 hybrid_search（不花真 token、不查库）
"""
from app.services.rag import graders
from app.services.chat.agents import faq_agent as fa


# ---------- 二元解析 ----------

def test_binary_negation_priority():
    assert graders._binary("no") is False
    assert graders._binary("NO, because ...") is False   # 否定优先
    assert graders._binary("yes") is True
    assert graders._binary("") is False                  # default
    assert graders._binary("maybe", default=True) is True


# ---------- 批量相关评 ----------

def test_grade_documents_filters(monkeypatch):
    docs = [{"content": "a"}, {"content": "b"}, {"content": "c"}]
    monkeypatch.setattr(graders, "call_llm",
                        lambda *a, **k: "yes no yes")
    kept = graders.grade_documents("问题", docs)
    assert [d["content"] for d in kept] == ["a", "c"]


def test_grade_documents_fail_open_on_llm_error(monkeypatch):
    docs = [{"content": "a"}, {"content": "b"}]
    def boom(*a, **k):
        raise ConnectionError("llm down")
    monkeypatch.setattr(graders, "call_llm", boom)
    kept = graders.grade_documents("问题", docs)
    assert kept == docs  # 评分器挂了不拦截


def test_grade_documents_token_mismatch_fail_open(monkeypatch):
    docs = [{"content": "a"}, {"content": "b"}]
    monkeypatch.setattr(graders, "call_llm", lambda *a, **k: "yes")  # 数量不对
    assert graders.grade_documents("问题", docs) == docs


# ---------- 评分闭环 ----------

DOCS = [{"content": "年假制度：满一年5天", "metadata": {"document_name": "HR手册"}}]


def _patch_loop(monkeypatch, *, gen_return="回答", hall=True, useful=True,
                search_docs=None, web_results=None):
    monkeypatch.setattr(fa, "grade_documents", lambda q, d: d)
    monkeypatch.setattr(fa, "_kb_generate", lambda *a, **k: gen_return)
    monkeypatch.setattr(fa, "grade_hallucination", lambda c, a: hall)
    monkeypatch.setattr(fa, "grade_answer", lambda q, a: useful)
    monkeypatch.setattr(fa, "transform_query", lambda q: q + " 精确")
    monkeypatch.setattr(fa, "hybrid_search",
                        lambda q, top_k=5: search_docs if search_docs is not None else DOCS)
    monkeypatch.setattr(fa, "web_search", lambda q: web_results or [])
    monkeypatch.setattr(fa, "_web_generate", lambda *a, **k: "网搜回答")


def test_loop_normal_path_returns_answer_with_citations(monkeypatch):
    _patch_loop(monkeypatch)
    out = fa._rag_loop("年假几天", [], "neutral", DOCS)
    assert out["response"] == "回答"
    assert out["source"] == "kb"
    assert out["citations"][0]["document_name"] == "HR手册"
    assert out["kb_missed"] is False


def test_loop_hallucination_twice_returns_correction(monkeypatch):
    """幻觉评两次不过 → 固定话术拦截（graph2 not supported 的有界版）"""
    _patch_loop(monkeypatch, hall=False)
    out = fa._rag_loop("年假几天", [], "neutral", DOCS)
    assert out["response"] == fa.CORRECTION
    assert out["corrected"] is True
    assert out["citations"] == []


def test_loop_not_useful_retries_then_returns(monkeypatch):
    """答非所问 → transform 重检索一轮（search_docs 给出新料）"""
    _patch_loop(monkeypatch, useful=False,
                search_docs=[{"content": "新料", "metadata": {"document_name": "新文档"}}])
    out = fa._rag_loop("年假几天", [], "neutral", DOCS)
    assert out["response"] == "回答"
    assert out["citations"][0]["document_name"] == "新文档"


def test_loop_empty_docs_falls_back_to_web(monkeypatch):
    """相关评后空料 → web 兜底（graph2 decide→web_search 边）"""
    _patch_loop(monkeypatch, search_docs=[],
                web_results=[{"title": "网页1", "content": "内容"}])
    # grade_documents 被打桩为恒等 → 传入空 + search 空 → 落 web
    out = fa._rag_loop("完全无关的问题", [], "neutral", [])
    assert out["source"] == "web"
    assert "网页1" not in out["response"]  # 上下文进的是 prompt，不进 response 结构断言


def test_loop_web_no_results_returns_no_data(monkeypatch):
    _patch_loop(monkeypatch, search_docs=[], web_results=[])
    out = fa._rag_loop("完全无关的问题", [], "neutral", [])
    assert out["response"] == fa.NO_DATA
    assert out["source"] == "none"
