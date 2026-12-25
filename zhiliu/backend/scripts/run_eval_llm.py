# -*- coding: utf-8 -*-
"""
评测三件套一键跑（会烧 LLM token，按约定手动执行）
 stages：
   gen    生成层全量评测（167 正例 × 完整 RAG 链路，最烧 token，支持断点续跑）
   ragas  RAGAS 四分离线评分（读最近一次 generation run，不重新生成）
   agent  Agent 工具调用评测（10 题真 LLM 选工具）
   all    依次跑上面三个
用法（在 backend/ 目录下）：
  D:/Anaconda/envs/researchflow/python.exe -X utf8 scripts/run_eval_llm.py --stage all
  D:/Anaconda/envs/researchflow/python.exe -X utf8 scripts/run_eval_llm.py --stage gen --limit 20   # 先小步试水
  D:/Anaconda/envs/researchflow/python.exe -X utf8 scripts/run_eval_llm.py --stage gen --resume     # 断点续跑
  D:/Anaconda/envs/researchflow/python.exe -X utf8 scripts/run_eval_llm.py --stage ragas --run-id 42
数据流：gen → eval_runs(mode=generation)+eval_results → ragas 读 run → report_ext.ragas 合并
退出码：0=成功 2=失败
"""
import argparse
import json
import os
import sys

from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def stage_gen(limit, resume):
    from app.services.quality.eval import run_generation_eval
    print(f"[gen] limit={limit or 'ALL'} resume={resume} …", flush=True)
    s = run_generation_eval("A", note="gen v3 full (242-case, bge-m3+450chunk+Milvus)",
                            limit=limit, resume=resume)
    keys = ("run_id", "case_count", "answerable_count", "hit1", "recall5",
            "faithfulness", "relevance", "refusal_rate", "duration_ms")
    print("GEN_SUMMARY " + json.dumps({k: s.get(k) for k in keys},
                                      ensure_ascii=False, indent=1))
    return s.get("run_id")


def latest_generation_run_id():
    from app.database import get_db
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute("SELECT MAX(id) AS mid FROM eval_runs WHERE mode='generation'")
            row = cur.fetchone()
            return row["mid"] if row else None
    finally:
        db.close()


def stage_ragas(run_id):
    from app.services.quality.eval import run_ragas
    rid = run_id or latest_generation_run_id()
    if not rid:
        print("[ragas] 还没有 generation run，先跑 --stage gen", file=sys.stderr)
        return 2
    print(f"[ragas] run_id={rid} …", flush=True)
    out = run_ragas(int(rid))
    print("RAGAS_SUMMARY " + json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return 0


def stage_agent(limit):
    from app.services.quality.eval import run_agent_eval
    print(f"[agent] limit={limit or 'ALL'} …", flush=True)
    out = run_agent_eval(limit=limit)
    print("AGENT_SUMMARY " + json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["gen", "ragas", "agent", "all"], default="all")
    ap.add_argument("--limit", type=int, default=None, help="gen/agent 只跑前 N 条（试水用）")
    ap.add_argument("--resume", action="store_true", help="gen 断点续跑")
    ap.add_argument("--run-id", type=int, default=None, help="ragas 指定 run（默认最近一次 generation）")
    args = ap.parse_args()

    stages = ["gen", "ragas", "agent"] if args.stage == "all" else [args.stage]
    for st in stages:
        if st == "gen":
            stage_gen(args.limit, args.resume)
        elif st == "ragas":
            rc = stage_ragas(args.run_id)
            if rc:
                return rc
        elif st == "agent":
            stage_agent(args.limit)
    print("\n全部完成 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
