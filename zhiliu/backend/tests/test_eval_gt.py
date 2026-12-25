"""
GT 滑窗校验单测（scripts/eval_gt_check.py 的 coverage 纯函数）
口径：8 字滑窗(step=4) 命中率 ≥ 0.5；GT≤8 字退化为子串判断
"""
import importlib.util
import os

_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "scripts", "eval_gt_check.py")
_spec = importlib.util.spec_from_file_location("eval_gt_check", _SCRIPT)
gt_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gt_mod)

DOC = "正式员工入职满一年后享有 5 天带薪年假，之后每满一年增加 1 天，上限 15 天。" \
      "年假按自然年计算，当年未休完的部分可延续至次年 3 月底前使用。"


def test_verbatim_gt_full_coverage():
    """逐字摘录 → 100%"""
    gt = "正式员工入职满一年后享有 5 天带薪年假"
    assert gt_mod.coverage(gt, DOC) == 1.0


def test_short_gt_substring():
    """≤8 字退化为子串判断"""
    assert gt_mod.coverage("5 天带薪年假", DOC) == 1.0
    assert gt_mod.coverage("完全无关内容", DOC) == 0.0


def test_paraphrase_fails():
    """改写型 GT（换说法/数字对不上）→ 低于阈值"""
    gt = "新员工转正之后每年能够拿到五天起步的带薪休假额度"
    assert gt_mod.coverage(gt, DOC) < 0.5


def test_empty_and_no_doc():
    assert gt_mod.coverage("", DOC) == 0.0
    assert gt_mod.coverage("任何答案", "") == 0.0


def test_cross_sentence_gt():
    """跨句拼接（仍在原文中）→ 达标"""
    gt = "享有 5 天带薪年假，之后每满一年增加 1 天，上限 15 天"
    assert gt_mod.coverage(gt, DOC) >= 0.5
