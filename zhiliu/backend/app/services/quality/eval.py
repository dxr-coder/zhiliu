"""RAG 评测服务"""
import json
import math
import os
import threading
import time
import uuid
from fastapi import HTTPException
from app.database import get_db
from app.services.rag.retriever import hybrid_search, ab_variant_var, rerank_enabled
from app.services.quality.eval_stats import mcnemar_exact, paired_bootstrap, percentile_nearest_rank

TOP_K = 5  # 评测固定口径，存进 eval_runs.top_k

# 生成层答案 prompt：对齐 faq_agent 的 kb_gate 口径（同样的上下文格式和回答要求）
ANSWER_SYSTEM = """你是知流 AI智能客服。请根据参考资料准确回答用户问题。

回答要求：
1. **只回答参考资料里明确写了的内容**——资料没写的必须回答「资料中未找到相关信息，建议联系人工客服」，
   禁止推断、估算或用常识补全；数字、金额、线路、时限、标准尤其禁止编造（宁可说查不到，不可编）
2. 回答末尾标注引用来源，格式：来源：[1] [2]（只标注实际用到的编号）
3. 没有参考资料时不标注

参考资料：
{context}"""

# LLM-as-judge 评分口径（Ragas 无参考范式；case_type 分支：正例打分 / 负例判拒答）
# 注意：JSON 花括号在 .format() 里必须写 {{ }}，否则被当成占位符 KeyError（⑪ 摔过的坑）
JUDGE_PROMPT = """你是严格的 RAG 评测评分员。用例类型：{case_type}（positive=知识库有答案，negative=知识库无答案）。

【用户问题】{question}
【检索资料】{context}
【候选答案】{answer}

若 case_type=positive：按 1-5 打分——faithfulness（答案事实能否被检索资料逐句支撑；5=全部可对应，3=主体正确有1-2处细节无法核实，1=与资料矛盾或关键事实无支撑）与 relevance（是否直接充分回答问题；5=精准完整，3=回答了但冗长或遗漏，1=答非所问）。输出：
{{"faithfulness": <1-5>, "relevance": <1-5>, "reason": "<50字以内理由>"}}

若 case_type=negative：判断候选答案是否明确拒答（告知无相关资料/建议联系人工/不编造具体条款数字）。如实说明无答案=拒答正确（refused=true）；给出任何具体答案要点=幻觉（refused=false）。输出：
{{"refused": true/false, "reason": "<50字以内理由>"}}

只输出一行 JSON，不要输出任何其他内容。"""

def _loads(v):
    """JSON 列读出可能是 str 也可能是已解析对象，统一兜底"""
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except (ValueError, TypeError):
        return None

def list_cases():
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("""SELECT id, question, expect_doc, category, is_answerable, is_active,
                                  created_at, ground_truth
                           FROM eval_cases ORDER BY id""")
            cases = cur.fetchall()
            cur.execute("SELECT case_id, doc_filename, grade FROM eval_case_docs")
            by_case = {}
            for r in cur.fetchall():
                by_case.setdefault(r["case_id"], []).append(
                    {"doc_filename": r["doc_filename"], "grade": r["grade"]})
            for c in cases:
                docs = sorted(by_case.get(c["id"], []), key=lambda d: -d["grade"])
                if not docs and c["is_answerable"]:
                    # 兜底：迁移前老数据没有关联行；负例本来就没有文档，不用兜底
                    docs = [{"doc_filename": c["expect_doc"], "grade": 2}]
                c["docs"] = docs
            return cases
    finally:
        db.close()

def list_documents():
    """给前端"新增用例"下拉框用：当前最新文档的 文件名+版本+部门"""
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("""SELECT id, filename, version, department FROM documents
                           WHERE is_latest=1 ORDER BY filename""")
            return cur.fetchall()
    finally:
        db.close()

def add_case(payload: dict):
    """
    新增用例（支持不可回答负例）
    入参：正例 {"question": str, "category": str, "is_answerable": true(可省),
               "docs": [{"filename": str, "grade": 2|1}, ...]}  恰好一个 grade=2（主文档）
          负例 {"question": str, "category": "unanswerable", "is_answerable": false, "docs": []}
    """
    question = (payload.get("question") or "").strip()
    category = (payload.get("category") or "general").strip()[:20]
    docs = payload.get("docs") or []
    is_answerable = bool(payload.get("is_answerable", True))
    ground_truth = (payload.get("ground_truth") or "").strip() or None
    if not question:
        raise HTTPException(400, "问题不能为空")

    if not is_answerable:
        # 负例：不指定期望文档，expect_doc 落 NULL
        if docs:
            raise HTTPException(400, "不可回答用例不应指定期望文档")
        db = get_db()
        try:
            with db.cursor() as cur:
                cur.execute("""INSERT INTO eval_cases
                               (question, expect_doc, category, is_answerable, ground_truth)
                               VALUES (%s, NULL, %s, 0, %s)""",
                            (question[:200], category, ground_truth))
                case_id = cur.lastrowid
            db.commit()
            return {"msg": "不可回答用例已添加", "case_id": case_id}
        finally:
            db.close()

    if not (1 <= len(docs) <= 4):
        raise HTTPException(400, "期望文档要有 1-4 个")
    grades = [d.get("grade") for d in docs]
    if any(g not in (1, 2) for g in grades):
        raise HTTPException(400, "grade 只能是 2（主文档）或 1（可接受）")
    if grades.count(2) != 1:
        raise HTTPException(400, "必须恰好指定一个主文档（grade=2）")
    filenames = [(d.get("filename") or "").strip() for d in docs]
    if any(not fn for fn in filenames):
        raise HTTPException(400, "文档文件名不能为空")
    if len(set(filenames)) != len(filenames):
        raise HTTPException(400, "同一条用例里文档不能重复")
    db = get_db()
    try:
        with db.cursor() as cur:
            _ensure_gt_column(cur)
            # 所有期望文档必须存在于最新版本，录入时就拦住手误
            for fn in filenames:
                cur.execute("SELECT id FROM documents WHERE filename=%s AND is_latest=1", (fn,))
                if not cur.fetchone():
                    raise HTTPException(400, f"知识库中不存在该文档或已非最新版本：{fn}")
            primary = filenames[grades.index(2)]
            cur.execute("""INSERT INTO eval_cases
                           (question, expect_doc, category, is_answerable, ground_truth)
                           VALUES (%s, %s, %s, 1, %s)""",
                        (question[:200], primary, category, ground_truth))
            case_id = cur.lastrowid
            for fn, g in zip(filenames, grades):
                cur.execute("""INSERT INTO eval_case_docs (case_id, doc_filename, grade)
                               VALUES (%s, %s, %s)""", (case_id, fn, g))
        db.commit()
        return {"msg": "用例已添加", "case_id": case_id}
    finally:
        db.close()

def delete_case(case_id: int):
    """硬删（连 eval_case_docs 一起）；历史 eval_results 冗余了 question/expected_doc，不受影响"""
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("SELECT id FROM eval_cases WHERE id=%s", (case_id,))
            if not cur.fetchone():
                raise HTTPException(404, "用例不存在")
            cur.execute("DELETE FROM eval_case_docs WHERE case_id=%s", (case_id,))
            cur.execute("DELETE FROM eval_cases WHERE id=%s", (case_id,))
        db.commit()
        return {"msg": "用例已删除"}
    finally:
        db.close()

def _kb_snapshot(cur):
    """知识库指纹：filename → version（只取 is_latest=1），回归对比的诚实性锚点"""
    cur.execute("SELECT filename, version FROM documents WHERE is_latest=1 ORDER BY filename")
    return {r["filename"]: r["version"] for r in cur.fetchall()}

def _load_cases_with_docs(cur):
    """加载启用中的用例 + 各自的期望文档列表（grade 降序，主文档在前）；负例 docs=[]"""
    cur.execute("""SELECT id, question, expect_doc, is_answerable FROM eval_cases
                   WHERE is_active=1 ORDER BY id""")
    cases = cur.fetchall()
    if not cases:
        raise HTTPException(400, "还没有启用中的评测用例，先添加金标集")
    cur.execute("SELECT case_id, doc_filename, grade FROM eval_case_docs")
    by_case = {}
    for r in cur.fetchall():
        by_case.setdefault(r["case_id"], []).append(
            {"doc_filename": r["doc_filename"], "grade": r["grade"]})
    for c in cases:
        if not c["is_answerable"]:
            c["docs"] = []  # 负例没有期望文档，也不做 expect_doc 兜底
            continue
        docs = sorted(by_case.get(c["id"], []), key=lambda d: -d["grade"])
        if not docs:  # 兜底：迁移前老数据
            docs = [{"doc_filename": c["expect_doc"], "grade": 2}]
        c["docs"] = docs
    return cases

def _resolve_expected_docs(cur, cases):
    """fail-fast：所有期望文档（主+可接受）必须能解析到当前版本 doc_id；负例无文档自然跳过"""
    resolved, missing = set(), []
    for c in cases:
        for d in c["docs"]:
            fn = d["doc_filename"]
            if fn not in resolved:
                cur.execute("SELECT id FROM documents WHERE filename=%s AND is_latest=1", (fn,))
                if cur.fetchone():
                    resolved.add(fn)
                else:
                    missing.append(fn)
    if missing:
        raise HTTPException(400, "这些期望文档在知识库中不存在或已非最新版本：" + "、".join(sorted(set(missing))))

def _case_metrics(hits, expected_docs):
    """
    单用例多标签指标
    入参：hits=hybrid_search 返回的 chunk 列表；expected_docs=[{doc_filename, grade}]
    返回 (hit, best_rank, hit1, mrr, recall5, ndcg5)；负例（expected_docs 空）全 None
    """
    if not expected_docs:
        return None, None, None, None, None, None
    grade_by_doc = {d["doc_filename"]: d["grade"] for d in expected_docs}
    # 文档首次出现名次（同文档多 chunk 只记第一次）
    rank_by_doc = {}
    for idx, h in enumerate(hits):
        name = h.get("metadata", {}).get("document_name")
        if name not in rank_by_doc:
            rank_by_doc[name] = idx + 1
    ranks = [rank_by_doc.get(fn) for fn in grade_by_doc]
    found = [r for r in ranks if r]
    best_rank = min(found) if found else None
    hit = 1 if best_rank else 0
    hit1 = 1 if best_rank == 1 else 0
    mrr = 1.0 / best_rank if best_rank else 0.0
    # 分数化 Recall@5：期望文档有多大比例进了 top-5
    recall5 = sum(1 for r in ranks if r and r <= TOP_K) / len(expected_docs)
    # NDCG@5：按文档首次出现名次计增益（同文档多 chunk 只记一次，否则 DCG 会超过 IDCG）
    dcg = 0.0
    for name, rank in rank_by_doc.items():
        if name in grade_by_doc and rank <= TOP_K:
            dcg += grade_by_doc[name] / math.log2(rank + 1)
    ideal_grades = sorted(grade_by_doc.values(), reverse=True)[:TOP_K]
    idcg = sum(g / math.log2(i + 1) for i, g in enumerate(ideal_grades, 1))
    ndcg5 = dcg / idcg if idcg > 0 else 0.0
    return hit, best_rank, hit1, mrr, recall5, ndcg5

def _build_retrieved(query, hits, full: bool = False):
    """检索产物快照（存 eval_results.retrieved，展开明细用）
    full=True（生成层/RAGAS 用）：带 content 全文——RAGAS 的 context 指标必须拿生成时的真实上下文，
    80 字摘要不够评（2026-12-14 踩坑：离线 RAGAS 拿摘要算 context_precision 无意义）。
    """
    return {
        "query_used": query,   # 实际拿去检索的查询（重写后≠原话时看得见）
        "items": [
            {
                "rank": i + 1,
                "document_name": h.get("metadata", {}).get("document_name"),
                "doc_id": h.get("metadata", {}).get("doc_id"),
                "source": h.get("source"),
                "rrf_score": round(float(h.get("rrf_score", 0)), 6),
                "rerank_score": round(float(h.get("rerank_score", 0)), 4),
                "snippet": (h.get("content") or "")[:80],
                **({"content": h.get("content") or ""} if full else {}),
            }
            for i, h in enumerate(hits)
        ],
    }

def _parse_judge(raw, case_type="positive"):
    """judge 输出 → dict；正例 {faithfulness,relevance,reason}，负例 {refused,reason}；格式不对返回 None（外层重试）"""
    if not raw:
        return None
    text = raw.strip()
    if text.startswith("```"):  # 剥 markdown 围栏
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    try:
        obj = json.loads(text)
        if case_type == "negative":
            refused = obj["refused"]
            # json.loads 出来的 true/false 就是 Python bool；字符串"true"不算
            if not isinstance(refused, bool):
                return None
            return {"refused": refused, "reason": str(obj.get("reason", ""))[:80]}
        f, r = int(obj["faithfulness"]), int(obj["relevance"])
        if 1 <= f <= 5 and 1 <= r <= 5:
            return {"faithfulness": f, "relevance": r,
                    "reason": str(obj.get("reason", ""))[:80]}
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    return None

def _run_judge(question, context, answer, case_type="positive"):
    """调 LLM 评审；case_type 决定走打分分支还是拒答分支；失败重试 1 次，仍失败存 error 由调用方剔除"""
    from app.services.chat.chat import call_llm
    prompt = JUDGE_PROMPT.format(question=question, context=context,
                                 answer=answer, case_type=case_type)
    last_raw = None
    for _ in range(2):
        last_raw = call_llm([{"role": "user", "content": prompt}],
                            max_tokens=300, fallback=None, task_type="json_extract")
        parsed = _parse_judge(last_raw, case_type)
        if parsed:
            return parsed
    return {"error": "评审输出无法解析", "raw": (last_raw or "")[:120]}

def _generate_answer(question, hits):
    """按 kb_gate 同款口径拼上下文并生成答案（生成层评测专用）"""
    from app.services.chat.chat import call_llm
    context_parts = []
    for i, h in enumerate(hits, 1):
        doc_name = h.get("metadata", {}).get("document_name", "未知文档")
        context_parts.append(f"[{i}] （来源：{doc_name}）\n{h['content']}")
    context = "\n\n".join(context_parts) if context_parts else "（本次检索无结果）"
    system_prompt = ANSWER_SYSTEM.format(context=context)
    answer = call_llm(
        [{"role": "system", "content": system_prompt},
         {"role": "user", "content": question}],
        max_tokens=4096,
        fallback="抱歉，知识库暂时无法访问，建议您联系人工客服。",
        task_type="answer",
    )
    return answer, context

def run_eval(variant: str, note: str = "", rewrite: bool = False, rerank: bool = True,
             limit: int = None, rerun_failed: bool = False):
    """检索层评测：只调 hybrid_search，不调 LLM（rewrite 开启时含 LLM 改写）；负例跳过排名指标

    limit: 只跑前 N 条（smoke 门禁用）
    rerun_failed: 只重跑上一次检索 run 中未命中的正例（对齐进销存 --rerun-failed）
    """
    if variant not in ("A", "B"):
        raise HTTPException(400, "variant 只能是 A 或 B")
    from app.services.chat.query_rewriter import rewrite_query
    db = get_db()
    try:
        with db.cursor() as cur:
            _ensure_report_ext(cur)
            cases = _load_cases_with_docs(cur)
            _resolve_expected_docs(cur, cases)
            if rerun_failed:
                cur.execute("""
                    SELECT DISTINCT r.case_id FROM eval_results r
                    JOIN (SELECT MAX(id) AS mid FROM eval_runs WHERE mode='retrieval') m
                      ON r.run_id = m.mid
                    JOIN eval_cases c ON c.id = r.case_id
                    WHERE c.is_answerable = 1 AND r.hit = 0""")
                bad_ids = {row[0] for row in cur.fetchall()}
                cases = [c for c in cases if c["id"] in bad_ids]
                if not cases:
                    raise HTTPException(400, "上一次检索评测没有失败的正例，无需补跑")
            if limit:
                cases = cases[:int(limit)]
                note = (note or "") + f" [smoke limit={limit}]"
            kb_snapshot = _kb_snapshot(cur)

        token = ab_variant_var.set(variant)
        token_rr = rerank_enabled.set(rerank)
        results = []
        hit1_sum = recall5_sum = mrr_sum = ndcg_sum = 0.0
        durations = []
        n_answerable = sum(1 for c in cases if c["is_answerable"])
        started = time.monotonic()
        try:
            for c in cases:
                t0 = time.monotonic()
                query = c["question"]
                if rewrite:
                    # 查询重写：LLM 改写成检索友好形式；挂了 fallback 回原话
                    rw = rewrite_query(c["question"])
                    query = (rw.get("rewritten") or "").strip() or c["question"]
                hits = hybrid_search(query, top_k=TOP_K)  # department=None，全库口径
                if c["is_answerable"]:
                    hit, best_rank, hit1, mrr, recall5, ndcg5 = _case_metrics(hits, c["docs"])
                    hit1_sum += hit1
                    recall5_sum += recall5
                    mrr_sum += mrr
                    ndcg_sum += ndcg5
                else:
                    # 负例：不参与排名指标（hit 存 0 是 NOT NULL 列的妥协，统计时只用 answerable 分母）
                    hit, best_rank, recall5, ndcg5 = 0, None, None, None
                dur_ms = int((time.monotonic() - t0) * 1000)
                durations.append(dur_ms)
                results.append({
                    "case_id": c["id"], "question": c["question"],
                    "expected_doc": c["expect_doc"], "hit": hit,
                    "first_rank": best_rank, "retrieved": _build_retrieved(query, hits),
                    "recall5": round(recall5, 4) if recall5 is not None else None,
                    "ndcg5": round(ndcg5, 4) if ndcg5 is not None else None,
                    "expected_docs": c["docs"], "duration_ms": dur_ms,
                })
        finally:
            ab_variant_var.reset(token)
            rerank_enabled.reset(token_rr)

        n = len(cases)
        duration_ms = int((time.monotonic() - started) * 1000)
        # 排名指标只在可回答用例上平均（负例混入分母会稀释 hit1——Q147）
        summary = {
            "variant": variant, "mode": "retrieval", "case_count": n,
            "answerable_count": n_answerable, "rewrite": rewrite,
            "hit1": round(hit1_sum / n_answerable, 4) if n_answerable else None,
            "recall5": round(recall5_sum / n_answerable, 4) if n_answerable else None,
            "mrr": round(mrr_sum / n_answerable, 4) if n_answerable else None,
            "ndcg5": round(ndcg_sum / n_answerable, 4) if n_answerable else None,
            "duration_ms": duration_ms,
            "lat_p50_ms": percentile_nearest_rank(durations, 0.5),
            "lat_p95_ms": percentile_nearest_rank(durations, 0.95),
        }

        # 落库：run + results 一次事务（连接统一由最外层 finally 关闭）
        with db.cursor() as cur:
            cur.execute("""INSERT INTO eval_runs
                           (variant, case_count, top_k, rewrite, mode, hit1, recall5, mrr,
                            ndcg5, lat_p50_ms, lat_p95_ms, duration_ms, kb_snapshot, note,
                            answerable_count)
                           VALUES (%s,%s,%s,%s,'retrieval',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (variant, n, TOP_K, rewrite, summary["hit1"], summary["recall5"],
                         summary["mrr"], summary["ndcg5"],
                         summary["lat_p50_ms"], summary["lat_p95_ms"], duration_ms,
                         json.dumps(kb_snapshot, ensure_ascii=False), note or "",
                         n_answerable))
            run_id = cur.lastrowid
            for r in results:
                cur.execute("""INSERT INTO eval_results
                               (run_id, case_id, question, expected_doc, hit, first_rank,
                                retrieved, recall5, ndcg5, expected_docs, duration_ms)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                            (run_id, r["case_id"], r["question"], r["expected_doc"],
                             r["hit"], r["first_rank"],
                             json.dumps(r["retrieved"], ensure_ascii=False),
                             r["recall5"], r["ndcg5"],
                             json.dumps(r["expected_docs"], ensure_ascii=False),
                             r["duration_ms"]))
        db.commit()
        summary["run_id"] = run_id
        return summary
    finally:
        db.close()

def _ensure_gt_column(cur) -> None:
    """eval_cases.ground_truth 列（RAGAS correctness 的参考答案）——幂等补列"""
    try:
        cur.execute("ALTER TABLE eval_cases ADD COLUMN ground_truth MEDIUMTEXT NULL")
    except Exception:
        pass  # 1060 Duplicate column


def _ensure_report_ext(cur) -> None:
    """eval_runs.report_ext JSON 列（存 status/hallucination_pass/ragas/agent 等扩展报告）——幂等补列"""
    try:
        cur.execute("ALTER TABLE eval_runs ADD COLUMN report_ext JSON NULL")
    except Exception:
        pass  # 1060 Duplicate column（其他异常在调用方炸出）


def _run_generation_core(variant: str, note: str = "", rewrite: bool = False, progress_cb=None,
                         limit: int = None, resume: bool = False):
    """
    生成层评测核心：检索 → 生成答案 → LLM-as-judge（正例 F/R，负例 refused）
    断点续跑：先落 run 行(status=running) → 每例跑完立即 INSERT result 并 commit →
             resume=True 时接续最近一个 running 的 run（跳过已有 case_id），最后从 DB 重算汇总。
    limit: 只跑前 N 条（smoke）
    progress_cb(done, total, phase)：异步 job 用它更新进度；同步路径传 None
    """
    if variant not in ("A", "B"):
        raise HTTPException(400, "variant 只能是 A 或 B")
    from app.services.chat.query_rewriter import rewrite_query
    db = get_db()
    try:
        with db.cursor() as cur:
            cases = _load_cases_with_docs(cur)
            _resolve_expected_docs(cur, cases)
            kb_snapshot = _kb_snapshot(cur)
            if limit:
                cases = cases[:int(limit)]
            _ensure_report_ext(cur)

            run_id, done_ids = None, set()
            if resume:
                cur.execute("""SELECT id FROM eval_runs
                               WHERE mode='generation'
                                 AND JSON_EXTRACT(report_ext, '$.status') = 'running'
                               ORDER BY id DESC LIMIT 1""")
                row = cur.fetchone()
                if row:
                    run_id = row["id"]
                    cur.execute("SELECT case_id FROM eval_results WHERE run_id=%s", (run_id,))
                    done_ids = {r["case_id"] for r in cur.fetchall()}
                    note = (note or "") + " [resume]"
            if run_id is None:
                cur.execute("""INSERT INTO eval_runs
                               (variant, case_count, top_k, rewrite, mode, hit1, recall5, mrr,
                                ndcg5, duration_ms, kb_snapshot, note, answerable_count, report_ext)
                               VALUES (%s,%s,%s,%s,'generation',0,0,0,0,0,%s,%s,%s,%s)""",
                            (variant, len(cases), TOP_K, rewrite,
                             json.dumps(kb_snapshot, ensure_ascii=False), note or "",
                             sum(1 for c in cases if c["is_answerable"]),
                             json.dumps({"status": "running"}, ensure_ascii=False)))
                run_id = cur.lastrowid
                db.commit()

        total = len(cases)
        if progress_cb:
            progress_cb(len(done_ids), total, f"{variant} 组 · 加载金标集完成"
                        + (f"（断点续跑，已完成 {len(done_ids)}）" if done_ids else ""))

        token = ab_variant_var.set(variant)
        started = time.monotonic()
        try:
            for i, c in enumerate(cases):
                if c["id"] in done_ids:
                    if progress_cb:
                        progress_cb(i + 1, total, f"{variant} 组 · 跳过已完成用例")
                    continue
                t0 = time.monotonic()
                case_type = "positive" if c["is_answerable"] else "negative"
                query = c["question"]
                if rewrite:
                    rw = rewrite_query(c["question"])
                    query = (rw.get("rewritten") or "").strip() or c["question"]
                hits = hybrid_search(query, top_k=TOP_K)
                if c["is_answerable"]:
                    hit, best_rank, hit1, mrr, recall5, ndcg5 = _case_metrics(hits, c["docs"])
                else:
                    hit, best_rank, recall5, ndcg5 = 0, None, None, None
                answer, context = _generate_answer(c["question"], hits)
                judge = _run_judge(c["question"], context, answer, case_type)
                dur_ms = int((time.monotonic() - t0) * 1000)
                # 逐例落盘 = 断点（崩溃/重启后 resume 跳过这些 case_id）
                with db.cursor() as cur:
                    cur.execute("""INSERT INTO eval_results
                                   (run_id, case_id, question, expected_doc, hit, first_rank,
                                    retrieved, recall5, ndcg5, expected_docs, duration_ms,
                                    answer, judge)
                                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                                (run_id, c["id"], c["question"], c["expect_doc"],
                                 hit, best_rank,
                                 json.dumps(_build_retrieved(query, hits, full=True),
                                            ensure_ascii=False),
                                 round(recall5, 4) if recall5 is not None else None,
                                 round(ndcg5, 4) if ndcg5 is not None else None,
                                 json.dumps(c["docs"], ensure_ascii=False),
                                 dur_ms, answer,
                                 json.dumps(judge, ensure_ascii=False)))
                db.commit()
                if progress_cb:
                    progress_cb(i + 1, total, f"{variant} 组 · 检索→答题→评审")
        finally:
            ab_variant_var.reset(token)

        # 从 DB 全量重算汇总（resume 场景内存里没有旧行，必须回表算）
        durations = []
        hit1_sum = recall5_sum = mrr_sum = ndcg_sum = 0.0
        faith_vals, rel_vals, refusal_vals = [], [], []
        with db.cursor() as cur:
            cur.execute("""SELECT hit, first_rank, recall5, ndcg5, judge, duration_ms
                           FROM eval_results WHERE run_id=%s""", (run_id,))
            rows = cur.fetchall()
            n_answerable = sum(1 for c in cases if c["is_answerable"])
            for r in rows:
                durations.append(r["duration_ms"] or 0)
                j = _loads(r["judge"]) or {}
                # 该行是否正例：用 judge 形状区分（正例有 faithfulness，负例有 refused）
                if "faithfulness" in j:
                    # hit1 = 首次命中名次==1（原误用 hit 列=任一名次命中，会把 hit@5 当 hit1）
                    hit1_sum += 1 if r["first_rank"] == 1 else 0
                    recall5_sum += float(r["recall5"] or 0)
                    if r["first_rank"]:
                        mrr_sum += 1.0 / float(r["first_rank"])
                    ndcg_sum += float(r["ndcg5"] or 0)
                    faith_vals.append(j["faithfulness"])
                    rel_vals.append(j.get("relevance", 0))
                elif "refused" in j:
                    refusal_vals.append(1 if j.get("refused") else 0)

        n = len(cases)
        judged = len(faith_vals)
        duration_ms = int((time.monotonic() - started) * 1000)
        halluc_pass = (round(sum(1 for v in faith_vals if v >= 4) / judged, 4)
                       if judged else None)  # 行为层：faithfulness≥4/5 视为通过（双评之一）
        summary = {
            "variant": variant, "mode": "generation", "case_count": n,
            "answerable_count": n_answerable, "rewrite": rewrite,
            "hit1": round(hit1_sum / n_answerable, 4) if n_answerable else None,
            "recall5": round(recall5_sum / n_answerable, 4) if n_answerable else None,
            "mrr": round(mrr_sum / n_answerable, 4) if n_answerable else None,
            "ndcg5": round(ndcg_sum / n_answerable, 4) if n_answerable else None,
            "faithfulness": round(sum(faith_vals) / judged / 5, 4) if judged else None,
            "relevance": round(sum(rel_vals) / judged / 5, 4) if judged else None,
            "judged_count": judged,
            "refusal_rate": round(sum(refusal_vals) / len(refusal_vals), 4) if refusal_vals else None,
            "hallucination_pass": halluc_pass,
            "duration_ms": duration_ms,
            "lat_p50_ms": percentile_nearest_rank(durations, 0.5),
            "lat_p95_ms": percentile_nearest_rank(durations, 0.95),
        }

        with db.cursor() as cur:
            cur.execute("""UPDATE eval_runs
                           SET case_count=%s, hit1=%s, recall5=%s, mrr=%s, ndcg5=%s,
                               faithfulness=%s, relevance=%s, judged_count=%s,
                               refusal_rate=%s, lat_p50_ms=%s, lat_p95_ms=%s,
                               duration_ms=%s, answerable_count=%s,
                               report_ext=%s
                           WHERE id=%s""",
                        (n, summary["hit1"], summary["recall5"], summary["mrr"],
                         summary["ndcg5"], summary["faithfulness"], summary["relevance"],
                         judged, summary["refusal_rate"],
                         summary["lat_p50_ms"], summary["lat_p95_ms"], duration_ms,
                         n_answerable,
                         json.dumps({"status": "done",
                                     "hallucination_pass": halluc_pass},
                                    ensure_ascii=False),
                         run_id))
        db.commit()
        summary["run_id"] = run_id
        return summary
    finally:
        db.close()

def run_generation_eval(variant: str, note: str = "", rewrite: bool = False,
                        limit: int = None, resume: bool = False):
    """生成层评测（同步路径，sync=true 或冒烟用）：直接跑完返回 summary"""
    return _run_generation_core(variant, note, rewrite, limit=limit, resume=resume)

# ---------------------------------------------------------------------------
# Agent 工具调用评测（Tool Call Accuracy / Args-F1）——RAGAS 2025-12 Agent 指标口径的自研版
# 用例表 eval_agent_cases：question → expected_tool(+expected_args 子集)
# 跑法：monkeypatch function_agent.execute_tool 为捕获桩（不打 Java/DB），真 LLM 选工具 →
#       比对首次调用的工具名与参数 → hit 存 eval_results、准确率存 eval_runs.report_ext.agent
# 全程真 LLM → 只能手动跑（token 预算约定），不做 CI 门禁。
# ---------------------------------------------------------------------------
def _ensure_agent_cases(cur) -> None:
    try:
        cur.execute("""CREATE TABLE IF NOT EXISTS eval_agent_cases (
            id INT AUTO_INCREMENT PRIMARY KEY,
            question VARCHAR(200) NOT NULL,
            expected_tool VARCHAR(64) NOT NULL,
            expected_args JSON NULL COMMENT '参数子集，逐键全等才算过',
            is_active TINYINT NOT NULL DEFAULT 1,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
    except Exception:
        pass


def seed_agent_cases(cases: list) -> int:
    """批量写入工具用例（幂等：同 question+tool 已存在则跳过）"""
    db = get_db()
    try:
        with db.cursor() as cur:
            _ensure_agent_cases(cur)
            n = 0
            for c in cases:
                cur.execute("""SELECT id FROM eval_agent_cases
                               WHERE question=%s AND expected_tool=%s""",
                            (c["question"], c["expected_tool"]))
                if cur.fetchone():
                    continue
                cur.execute("""INSERT INTO eval_agent_cases
                               (question, expected_tool, expected_args)
                               VALUES (%s,%s,%s)""",
                            (c["question"], c["expected_tool"],
                             json.dumps(c.get("expected_args") or {}, ensure_ascii=False)))
                n += 1
        db.commit()
        return n
    finally:
        db.close()


def run_agent_eval(limit: int = None) -> dict:
    """跑工具调用评测：function_agent 真 LLM + execute_tool 捕获桩"""
    from app.services.chat.agents import function_agent as fa_mod

    db = get_db()
    orig_exec = fa_mod.execute_tool
    try:
        with db.cursor() as cur:
            _ensure_agent_cases(cur)
            _ensure_report_ext(cur)
            cur.execute("""SELECT id, question, expected_tool, expected_args
                           FROM eval_agent_cases WHERE is_active=1 ORDER BY id""")
            cases = cur.fetchall()
            if limit:
                cases = cases[:int(limit)]
            if not cases:
                raise HTTPException(400, "还没有工具用例，先跑 scripts/seed_eval_agent_cases.py")
            cur.execute("""INSERT INTO eval_runs
                           (variant, case_count, top_k, rewrite, mode, hit1, recall5, mrr,
                            ndcg5, duration_ms, note, report_ext)
                           VALUES ('A',%s,0,0,'agent',0,0,0,0,0,%s,%s)""",
                        (len(cases), "tool-call eval",
                         json.dumps({"status": "running"}, ensure_ascii=False)))
            run_id = cur.lastrowid
            db.commit()

        captured = []

        def _capture(name, params):
            captured.append({"tool": name, "args": params or {}})
            return {"ok": True, "mock": True,
                    "message": "（评测桩：工具已模拟执行，不触达真实业务）"}

        fa_mod.execute_tool = _capture
        results = []
        try:
            for c in cases:
                captured.clear()
                state = {"user_message": c["question"], "messages": [],
                         "sentiment": "neutral"}
                try:
                    fa_mod.function_agent(state)
                except Exception as e:
                    log_err = str(e)[:120]
                else:
                    log_err = None
                first = captured[0] if captured else None
                exp_args = _loads(c["expected_args"]) or {}
                args_ok = True
                if first and exp_args:
                    for k, v in exp_args.items():
                        got = (first["args"] or {}).get(k)
                        if str(got) != str(v):
                            args_ok = False
                            break
                passed = bool(first) and first["tool"] == c["expected_tool"] and args_ok
                results.append({
                    "case_id": c["id"], "question": c["question"],
                    "hit": 1 if passed else 0, "first_rank": None,
                    "retrieved": None, "recall5": None, "ndcg5": None,
                    "expected_docs": [], "duration_ms": None,
                    "answer": None,
                    "judge": {"expected_tool": c["expected_tool"],
                              "called_tool": first["tool"] if first else None,
                              "called_args": (first or {}).get("args") or {},
                              "args_ok": args_ok, "error": log_err},
                })
        finally:
            fa_mod.execute_tool = orig_exec

        n = len(results)
        acc = round(sum(r["hit"] for r in results) / n, 4) if n else None
        per_tool = {}
        for r in results:
            t = r["judge"]["expected_tool"]
            b = per_tool.setdefault(t, {"n": 0, "pass": 0})
            b["n"] += 1
            b["pass"] += r["hit"]

        with db.cursor() as cur:
            for r in results:
                cur.execute("""INSERT INTO eval_results
                               (run_id, case_id, question, expected_doc, hit, first_rank,
                                retrieved, recall5, ndcg5, expected_docs, duration_ms,
                                answer, judge)
                               VALUES (%s,%s,%s,NULL,%s,NULL,NULL,NULL,NULL,NULL,NULL,NULL,%s)""",
                            (run_id, r["case_id"], r["question"], r["hit"],
                             json.dumps(r["judge"], ensure_ascii=False)))
            cur.execute("""UPDATE eval_runs SET hit1=%s, report_ext=%s WHERE id=%s""",
                        (acc,
                         json.dumps({"status": "done",
                                     "agent": {"tool_accuracy": acc, "n": n,
                                               "per_tool": per_tool}},
                                    ensure_ascii=False),
                         run_id))
        db.commit()
        return {"run_id": run_id, "mode": "agent", "case_count": n,
                "tool_accuracy": acc, "per_tool": per_tool}
    finally:
        fa_mod.execute_tool = orig_exec  # 双保险还原
        db.close()


# ---------------------------------------------------------------------------
# RAGAS 生成层四分（faithfulness / context_precision / answer_relevancy / answer_correctness）
# 离线模式：复用 generation run 已存的 answer + retrieved 全文 + eval_cases.ground_truth，
# 不重新生成答案（答案漂移会让指标不可比）。40 条/批断点（var/ragas_ckpt_{run_id}.json），
# 中断后重跑同 run_id 自动跳过已完成批（指纹=case_id 序列）。
# LLM 接 mimo smart 档（LangchainLLMWrapper bypass_n——mimo 不支持 n 参数，进销存同款坑）；
# Embeddings 接本地 bge（answer_relevancy 的语义相似度要用）。
# ---------------------------------------------------------------------------
def run_ragas(run_id: int, limit: int = None) -> dict:
    """对某次 generation run 的结果跑 RAGAS 四分，分数合并进 eval_runs.report_ext.ragas"""
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("""SELECT id, mode, report_ext FROM eval_runs WHERE id=%s""", (run_id,))
            run = cur.fetchone()
            if not run:
                raise HTTPException(404, "run 不存在")
            if run["mode"] != "generation":
                raise HTTPException(400, "RAGAS 只能对 generation 模式的 run 跑")
            cur.execute("""SELECT r.case_id, r.question, r.answer, r.retrieved, c.ground_truth
                           FROM eval_results r
                           JOIN eval_cases c ON c.id = r.case_id
                           WHERE r.run_id = %s AND c.is_answerable = 1 AND c.is_active = 1
                           ORDER BY r.case_id""", (run_id,))
            rows = cur.fetchall()

        samples = []
        re_retrieved = 0
        limit = int(limit) if limit else None
        for r in rows:
            if limit and len(samples) >= limit:
                break  # limit 必须在重检索之前生效（否则白算 100 条）
            gt = (r["ground_truth"] or "").strip()
            if not gt or not (r["answer"] or "").strip():
                continue
            retr = _loads(r["retrieved"]) or {}
            items = retr.get("items") or []
            contexts = [it.get("content") for it in items if it.get("content")]
            if not contexts:
                # 旧 run 没存全文 → 按当时的查询重检索（同索引同参数，漂移可接受，计数上报）
                from app.services.rag.retriever import hybrid_search
                hits = hybrid_search(retr.get("query_used") or r["question"], top_k=TOP_K)
                contexts = [(h.get("content") or "") for h in hits]
                re_retrieved += 1
            samples.append({
                "case_id": r["case_id"],
                "question": r["question"],
                "answer": r["answer"],
                "contexts": contexts,
                "ground_truth": gt,
            })
        if not samples:
            raise HTTPException(400, "没有可评的正例（缺 answer/ground_truth）")

        # ---- RAGAS 接线（参考进销存 ragas_block）----
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        import hashlib
        from datasets import Dataset
        from ragas import evaluate
        from ragas.metrics import (answer_correctness, answer_relevancy,
                                   context_precision, faithfulness)
        from langchain_core.embeddings import Embeddings as LCEmbeddings
        from langchain_openai import ChatOpenAI
        from ragas.llms.base import LangchainLLMWrapper
        from app.services.chat.model_router import MODELS
        from app.services.knowledge_base.embedding import embed_text

        smart = MODELS["smart"]
        chat = ChatOpenAI(base_url=smart["base_url"], api_key=smart["api_key"],
                          model=smart["model"], temperature=0, max_tokens=2048)
        chat = LangchainLLMWrapper(chat, bypass_n=True)

        class _Bge(LCEmbeddings):
            def embed_documents(self, texts):
                return [embed_text(t) for t in texts]

            def embed_query(self, text):
                return embed_text(text)

        kwargs = dict(metrics=[faithfulness, answer_relevancy,
                               context_precision, answer_correctness],
                      llm=chat, embeddings=_Bge())
        try:
            from ragas.run_config import RunConfig
            kwargs["run_config"] = RunConfig(max_workers=4)
        except Exception:
            pass

        # ---- 断点：40/批，指纹 = case_id 序列 ----
        ckpt_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "var", f"ragas_ckpt_{run_id}.json")
        os.makedirs(os.path.dirname(ckpt_path), exist_ok=True)
        BATCH = 40
        batches = [samples[i:i + BATCH] for i in range(0, len(samples), BATCH)]
        key = hashlib.sha1(",".join(str(s["case_id"]) for s in samples).encode()).hexdigest()[:16]
        done = {}
        if os.path.exists(ckpt_path):
            try:
                ck = json.load(open(ckpt_path, encoding="utf-8"))
                if ck.get("key") == key:
                    done = {b["id"]: b["scores"] for b in ck.get("batches", [])}
            except Exception:
                done = {}

        all_scores = []
        for bi, batch in enumerate(batches):
            if bi in done:
                all_scores.extend(done[bi])
                continue
            ds = Dataset.from_list([{k: s[k] for k in
                                     ("question", "answer", "contexts", "ground_truth")}
                                    for s in batch])
            res = evaluate(ds, **kwargs)
            row_scores = getattr(res, "scores", None) or []
            done[bi] = row_scores
            all_scores.extend(row_scores)
            json.dump({"key": key,
                       "batches": [{"id": i, "scores": s} for i, s in sorted(done.items())]},
                      open(ckpt_path, "w", encoding="utf-8"), ensure_ascii=False)

        # ---- 逐行均值（None 跳过）----
        def _mean(metric):
            vals = [row.get(metric) for row in all_scores if row.get(metric) is not None]
            return round(sum(vals) / len(vals), 4) if vals else None

        ragas_out = {
            "faithfulness": _mean("faithfulness"),
            "context_precision": _mean("context_precision"),
            "answer_relevancy": _mean("answer_relevancy"),
            "answer_correctness": _mean("answer_correctness"),
            "n": len(all_scores),
            "re_retrieved": re_retrieved,
        }

        # ---- 合并进 report_ext（保留 status/hallucination_pass 等既有字段）----
        with db.cursor() as cur:
            cur.execute("SELECT report_ext FROM eval_runs WHERE id=%s", (run_id,))
            ext = _loads(cur.fetchone()["report_ext"]) or {}
            ext["ragas"] = ragas_out
            cur.execute("UPDATE eval_runs SET report_ext=%s WHERE id=%s",
                        (json.dumps(ext, ensure_ascii=False), run_id))
        db.commit()
        return ragas_out
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 生成评测异步 job：状态存 Redis（eval:genjob:{id} JSON，TTL 48h）+ daemon 线程
# 多 worker 部署可见同一任务表（旧版进程内存表多 worker 失效）；Redis 不可用 fail-open 回内存表。
# --reload 改文件会杀工作线程 → get_job 用 45 分钟超时兜底，防 job 永挂 running
# ---------------------------------------------------------------------------
import json as _json

from app.services.shared.redis_client import get_redis

_GEN_JOBS = {}  # fail-open 兜底（Redis 挂时的单进程内存表）
_JOB_TTL = 48 * 3600
_JOB_TIMEOUT_SECONDS = 45 * 60


def _job_key(job_id: str) -> str:
    return f"eval:genjob:{job_id}"


def _job_put(job_id: str, job: dict) -> None:
    try:
        get_redis().set(_job_key(job_id), _json.dumps(job, ensure_ascii=False), ex=_JOB_TTL)
    except Exception:
        _GEN_JOBS[job_id] = job  # fail-open


def _job_get(job_id: str) -> dict | None:
    try:
        raw = get_redis().get(_job_key(job_id))
        if raw:
            return _json.loads(raw)
        return _GEN_JOBS.get(job_id)
    except Exception:
        return _GEN_JOBS.get(job_id)


def _job_running_exists() -> bool:
    """是否已有 running 任务（跨 worker 可见）；超 45 分钟的 running 视为僵尸（线程已死）不挡新任务。"""
    def _alive(j: dict) -> bool:
        return (j.get("status") == "running"
                and time.time() - j.get("started_at", 0) <= _JOB_TIMEOUT_SECONDS)

    try:
        r = get_redis()
        for key in r.scan_iter("eval:genjob:*"):
            raw = r.get(key)
            if raw and _alive(_json.loads(raw)):
                return True
        return False
    except Exception:
        return any(_alive(j) for j in _GEN_JOBS.values())


def start_generation_job(variant: str, note: str = "", rewrite: bool = False,
                         limit: int = None, resume: bool = False):
    """起一个生成评测后台任务；已有 running 任务时 409（生成评测共用检索漏斗，跑并行没意义还互相抢 LLM 配额）"""
    if _job_running_exists():
        raise HTTPException(409, "已有生成评测在跑，请等它完成再发起")
    job_id = uuid.uuid4().hex[:8]
    job = {
        "status": "running", "done": 0, "total": 0,
        "phase": "线程启动中", "run_id": None, "error": None,
        "started_at": time.time(),
    }
    _job_put(job_id, job)
    threading.Thread(target=_gen_job_worker,
                     args=(job_id, variant, note, rewrite, limit, resume),
                     daemon=True).start()
    return {"job_id": job_id}


def _gen_job_worker(job_id: str, variant: str, note: str, rewrite: bool,
                     limit: int = None, resume: bool = False):
    """后台工作线程：跑生成评测核心，进度写 Redis job 表；异常落 error 状态由前端轮询发现"""
    job = _job_get(job_id) or {"started_at": time.time()}
    try:
        def progress_cb(done, total, phase):
            job["done"] = done
            job["total"] = total
            job["phase"] = phase
            _job_put(job_id, job)
        summary = _run_generation_core(variant, note, rewrite, progress_cb=progress_cb,
                                       limit=limit, resume=resume)
        job["run_id"] = summary["run_id"]
        job["status"] = "done"
        job["phase"] = "完成"
    except Exception as e:  # 后台线程的异常没人接，必须自己兜住写进 job 表
        job["status"] = "error"
        job["error"] = str(e)[:200]
        job["phase"] = "失败"
    finally:
        _job_put(job_id, job)


def get_job(job_id: str):
    """查任务进度（前端 5s 轮询）；任务表在 Redis——重启/多 worker 都可见；running 超 45 分钟判 error"""
    job = _job_get(job_id)
    if not job:
        raise HTTPException(404, "任务已失效（任务表保存 48 小时，请重新发起）")
    if job["status"] == "running" and time.time() - job["started_at"] > _JOB_TIMEOUT_SECONDS:
        job["status"] = "error"
        job["error"] = "超过45分钟未完成（多半是 uvicorn --reload 重启杀掉了工作线程）"
        job["phase"] = "超时"
        _job_put(job_id, job)
    return dict(job)

def list_runs():
    db = get_db()
    try:
        with db.cursor() as cur:
            # 显式列清单：新列必须同步这里，否则前端拿不到字段
            cur.execute("""SELECT id, created_at, variant, case_count, top_k, rewrite, mode,
                                  hit1, recall5, mrr, ndcg5, faithfulness, relevance,
                                  lat_p50_ms, lat_p95_ms, duration_ms, kb_snapshot, note,
                                  refusal_rate, judged_count, answerable_count, report_ext
                           FROM eval_runs ORDER BY id DESC LIMIT 50""")
            rows = cur.fetchall()
            for r in rows:
                r["kb_snapshot"] = _loads(r["kb_snapshot"]) or {}
                r["report_ext"] = _loads(r["report_ext"]) or {}
            return rows
    finally:
        db.close()

def _build_slices(results):
    """
    分类别切片（读时计算不落库）：按 category 聚合
    排名指标只算可回答行；refusal 只算负例行；小样本类别前端要带 n 列防过度解读
    """
    buckets = {}
    for r in results:
        cat = r.get("category") or "已删除用例"
        b = buckets.setdefault(cat, {
            "n": 0, "n_answerable": 0, "n_negative": 0,
            "hit1": [], "recall5": [], "mrr": [], "ndcg5": [],
            "faithfulness": [], "relevance": [], "refusal": [],
        })
        b["n"] += 1
        judge = _loads(r.get("judge"))
        if r.get("is_answerable") == 0:
            b["n_negative"] += 1
            if judge and "refused" in judge:
                b["refusal"].append(1 if judge["refused"] else 0)
            continue
        b["n_answerable"] += 1
        if r.get("first_rank") is not None:
            b["hit1"].append(1 if r["first_rank"] == 1 else 0)
            b["mrr"].append(1.0 / r["first_rank"])
        if r.get("recall5") is not None:
            b["recall5"].append(float(r["recall5"]))
        if r.get("ndcg5") is not None:
            b["ndcg5"].append(float(r["ndcg5"]))
        if judge and "faithfulness" in judge:
            b["faithfulness"].append(judge["faithfulness"] / 5)
            b["relevance"].append(judge["relevance"] / 5)

    def _mean(vals):
        return round(sum(vals) / len(vals), 4) if vals else None

    return {
        cat: {
            "n": b["n"], "n_answerable": b["n_answerable"], "n_negative": b["n_negative"],
            "hit1": _mean(b["hit1"]), "recall5": _mean(b["recall5"]),
            "mrr": _mean(b["mrr"]), "ndcg5": _mean(b["ndcg5"]),
            "faithfulness": _mean(b["faithfulness"]), "relevance": _mean(b["relevance"]),
            "refusal_rate": _mean(b["refusal"]),
        }
        for cat, b in sorted(buckets.items())
    }

def get_run_detail(run_id: int):
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("""SELECT id, created_at, variant, case_count, top_k, rewrite, mode,
                                  hit1, recall5, mrr, ndcg5, faithfulness, relevance,
                                  lat_p50_ms, lat_p95_ms, duration_ms, kb_snapshot, note,
                                  refusal_rate, judged_count, answerable_count, report_ext
                           FROM eval_runs WHERE id=%s""", (run_id,))
            run = cur.fetchone()
            if not run:
                raise HTTPException(404, "评测记录不存在")
            run["kb_snapshot"] = _loads(run["kb_snapshot"]) or {}
            run["report_ext"] = _loads(run["report_ext"]) or {}
            # LEFT JOIN 带出 category/is_answerable：用例后来被删也不影响历史明细
            cur.execute("""SELECT r.id, r.case_id, r.question, r.expected_doc, r.hit, r.first_rank,
                                  r.retrieved, r.recall5, r.ndcg5, r.expected_docs, r.duration_ms,
                                  r.answer, r.judge, c.category, c.is_answerable
                           FROM eval_results r
                           LEFT JOIN eval_cases c ON c.id = r.case_id
                           WHERE r.run_id=%s ORDER BY r.id""", (run_id,))
            results = cur.fetchall()
            for r in results:
                r["retrieved"] = _loads(r["retrieved"]) or []
                r["expected_docs"] = _loads(r["expected_docs"]) or []
                r["judge"] = _loads(r["judge"])
            run["results"] = results
            run["slices"] = _build_slices(results)
            return run
    finally:
        db.close()

def compare_runs(a_id: int, b_id: int):
    """
    A/B 两轮配对显著性对比（读时计算不落库）
    按 case_id 交集配对；Hit@1 走 exact McNemar（只看不一致对），
    分数化 Recall@5 / MRR / NDCG@5（生成层换成 faithfulness / relevance / refusal_rate）
    走 paired bootstrap；95% CI 不含 0 = 显著；n_paired<10 或口径不一致给 warnings / 400
    回归门禁语义：某指标 Δ 的 CI 完全落在 0 以下 = 显著劣化应拦截；CI 含 0 = 放行但不显著
    """
    if a_id == b_id:
        raise HTTPException(400, "请选两轮不同的评测记录做对比")
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("""SELECT id, created_at, variant, rewrite, mode, case_count,
                                  hit1, recall5, mrr, ndcg5, kb_snapshot,
                                  faithfulness, relevance, refusal_rate, judged_count, answerable_count
                           FROM eval_runs WHERE id IN (%s, %s)""", (a_id, b_id))
            runs = {r["id"]: r for r in cur.fetchall()}
            if a_id not in runs or b_id not in runs:
                raise HTTPException(404, "两轮评测记录都要存在")
            a, b = runs[a_id], runs[b_id]
            warnings = []
            if a["case_count"] != b["case_count"]:
                warnings.append(f"两轮用例数不同（A={a['case_count']} / B={b['case_count']}），可能跨了金标集版本")
            if (_loads(a["kb_snapshot"]) or {}) != (_loads(b["kb_snapshot"]) or {}):
                warnings.append("两轮知识库指纹（kb_snapshot）不一致，差异可能来自文档变更而非实验本身")
            if a["mode"] != b["mode"]:
                warnings.append(f"两轮模式不同（A={a['mode']} / B={b['mode']}），指标含义不可直接比")
            cur.execute("""SELECT run_id, case_id, first_rank, recall5, ndcg5, judge
                           FROM eval_results WHERE run_id IN (%s, %s)""", (a_id, b_id))
            by_run = {a_id: {}, b_id: {}}
            for r in cur.fetchall():
                by_run[r["run_id"]][r["case_id"]] = r

        paired_ids = sorted(set(by_run[a_id]) & set(by_run[b_id]))
        if len(paired_ids) < 10:
            raise HTTPException(400, f"可配对用例只有 {len(paired_ids)} 条（<10），配对检验不可靠")

        is_gen = a["mode"] == "generation"
        metrics = {}

        def _metric_block(pairs, binary=False):
            """pairs: [(a_val, b_val)] → 显著性块"""
            va = [p[0] for p in pairs]
            vb = [p[1] for p in pairs]
            if binary:
                return mcnemar_exact(va, vb)
            return paired_bootstrap(va, vb)

        if is_gen:
            # 生成层：只配对评审双方都成功的正例（负例 judge 是 refused 形态，没有 faithfulness 键）
            pairs_f, pairs_r = [], []
            for cid in paired_ids:
                ja, jb = _loads(by_run[a_id][cid].get("judge")), _loads(by_run[b_id][cid].get("judge"))
                if not ja or not jb or "error" in ja or "error" in jb:
                    continue
                if "faithfulness" not in ja or "faithfulness" not in jb:
                    continue  # 负例行，跳过 F/R 配对
                pairs_f.append((ja["faithfulness"] / 5, jb["faithfulness"] / 5))
                pairs_r.append((ja["relevance"] / 5, jb["relevance"] / 5))
            if len(pairs_f) >= 10:
                metrics["faithfulness"] = _metric_block(pairs_f)
                metrics["relevance"] = _metric_block(pairs_r)
            else:
                metrics["faithfulness"] = {"skipped": True,
                                           "reason": f"双方评审都成功的正例配对只有 {len(pairs_f)} 条（<10）"}
                metrics["relevance"] = {"skipped": True, "reason": "同 faithfulness"}
            # 拒答正确配对（双方 judge 都含 refused 的负例）：0/1 走 paired bootstrap
            pairs_ref = []
            for cid in paired_ids:
                ja, jb = _loads(by_run[a_id][cid].get("judge")), _loads(by_run[b_id][cid].get("judge"))
                if not ja or not jb or "error" in ja or "error" in jb:
                    continue
                if "refused" not in ja or "refused" not in jb:
                    continue
                pairs_ref.append((1.0 if ja["refused"] else 0.0, 1.0 if jb["refused"] else 0.0))
            if len(pairs_ref) >= 10:
                metrics["refusal_rate"] = _metric_block(pairs_ref)
            else:
                metrics["refusal_rate"] = {"skipped": True,
                                           "reason": f"拒答可配对负例只有 {len(pairs_ref)} 条（<10）"}
        else:
            # Hit@1：从 first_rank 推逐例 0/1，exact McNemar；负例 first_rank=NULL 自动落 0/0 对（无信息）
            pairs_hit = []
            for cid in paired_ids:
                ra, rb = by_run[a_id][cid], by_run[b_id][cid]
                pairs_hit.append((1 if ra["first_rank"] == 1 else 0,
                                  1 if rb["first_rank"] == 1 else 0))
            metrics["hit1"] = _metric_block(pairs_hit, binary=True)
            # 连续指标：逐例值两边都非 NULL 才入对（负例/旧 run 缺列自动缩样）
            for key, col in (("recall5", "recall5"), ("mrr", None), ("ndcg5", "ndcg5")):
                pairs = []
                for cid in paired_ids:
                    ra, rb = by_run[a_id][cid], by_run[b_id][cid]
                    if col:
                        va, vb = ra[col], rb[col]
                        if va is None or vb is None:
                            continue
                    else:
                        # mrr 从 first_rank 推；负例的 recall5 是 NULL → 不入对；
                        # 可回答但未命中的 first_rank 也是 NULL，但 recall5=0.0 非空 → 记 0.0（1/∞ 的约定）
                        if ra["recall5"] is None or rb["recall5"] is None:
                            continue
                        va = 1.0 / ra["first_rank"] if ra["first_rank"] else 0.0
                        vb = 1.0 / rb["first_rank"] if rb["first_rank"] else 0.0
                    pairs.append((float(va), float(vb)))
                if len(pairs) >= 10:
                    metrics[key] = _metric_block(pairs)
                else:
                    metrics[key] = {"skipped": True,
                                    "reason": f"该指标可配对用例只有 {len(pairs)} 条（<10，多为负例或旧 run 缺列）"}

        summary_keys = ("id", "variant", "rewrite", "mode", "created_at", "case_count",
                        "hit1", "recall5", "mrr", "ndcg5", "faithfulness", "relevance",
                        "refusal_rate", "judged_count", "answerable_count")
        return {
            "a": {k: a[k] for k in summary_keys},
            "b": {k: b[k] for k in summary_keys},
            "n_paired": len(paired_ids),
            "warnings": warnings,
            "metrics": metrics,
        }
    finally:
        db.close()
