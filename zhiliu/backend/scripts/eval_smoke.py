# 功能：检索层评测门禁（smoke）——recall5/hit1 低于阈值即非零退出，供 CI eval-gate 断言
# 数据流向：eval_smoke → run_eval(variant=A, limit=N) → 阈值断言 → exit 0/1
# 口径：纯检索（不调 LLM，rewrite 关闭），负例不进排名分母；每跑一次落一条 mode=retrieval run
# 用法：
#   python scripts/eval_smoke.py --limit 20 --min-recall5 0.9 --min-hit1 0.7
#   python scripts/eval_smoke.py --limit 20 --min-recall5 0.9 --min-hit1 0.7 --min-refusal -
# 退出码：0=过门禁 1=低于阈值 2=环境/用例问题
import argparse
import json
import os
import sys

# 与 main.py 同款：先加载 .env（DB 密码/API key），再 import app
from dotenv import load_dotenv
load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20, help="只跑前 N 条（smoke）")
    ap.add_argument("--min-recall5", type=float, default=0.9)
    ap.add_argument("--min-hit1", type=float, default=0.7)
    ap.add_argument("--variant", default="A", choices=["A", "B"])
    args = ap.parse_args()

    try:
        from app.services.quality.eval import run_eval
        summary = run_eval(args.variant, note=f"ci-smoke limit={args.limit}",
                           rewrite=False, limit=args.limit)
    except Exception as e:
        print(f"EVAL ENV ERROR: {type(e).__name__}: {e}")
        return 2

    print(json.dumps(summary, ensure_ascii=False, indent=1))
    recall5 = summary.get("recall5") or 0
    hit1 = summary.get("hit1") or 0
    ok = True
    if recall5 < args.min_recall5:
        print(f"GATE FAIL: recall5 {recall5} < {args.min_recall5}")
        ok = False
    if hit1 < args.min_hit1:
        print(f"GATE FAIL: hit1 {hit1} < {args.min_hit1}")
        ok = False
    if ok:
        print(f"EVAL GATE PASS (recall5={recall5} hit1={hit1})")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
