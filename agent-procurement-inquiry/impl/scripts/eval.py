"""步骤 12-13（手册 13.1⑫⑬ / 第 11 章）：评测集、灰度对照、500 单回测对账。

【A】评测口径：字段级 F1 / 字段级准确率（不是整条需求全对），整单全对率约 78% 分开报；
    基线是正则 + 规则模板 62.4%，在**同一留出集**上对比；冻结测试集与调参隔离。
【A】P99 计时起点按第 11 章：同步阶段（模型侧 17s 是【A】口径、不是端到端），
    3 分钟 = 180s 不含供应商回价等待；其余是检索/归一化/单据渲染等确定性计算。
【A】覆盖率 +35% 是**相对提升**、分母是符合资质的供应商数（人工名录约 12 家 → 系统约 16 家）；
    复核率 15% 是异常单占比（100% 每单全量核对 → 15% 仅异常触发，绝对下降 85 点）。
【B】500 条 / κ0.87 / 8:2 / 误报率 12% 等为补全待换值，config.yaml 中留 null + TODO，
    **不以补全值冒充实测**，报告统一标注「需核一下」。
【C】样例数据全部程序化生成，不虚构真实业务数据或实测数字；本脚本产出的是
    「口径对账 + 离线机制演示」，不是项目实测结果。

用法: python -m scripts.eval [--out eval/eval_report.json]
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from app import config
from app.fields import QwenStructuredOutput, parse_requirement

ROOT = Path(__file__).resolve().parent.parent
GOLDEN_FIELDS = ["category", "spec", "quantity", "deadline_days", "material"]


def frozen_testset(n: int | None = None) -> dict:
    """【A】来源：历史询价单脱敏后人工改写成口语化表达（规避「措辞太像原文、指标虚高」）；
    离线复刻用确定性规则改写，规模取自 config【B】，未确认时用小的演示规模并标注。
    【B】按品类分层 8:2、双人标注 κ、关键字段 100% 检查 —— 值待换，不编数。
    """
    cfg = config.get_config()
    size = n or cfg.get("eval_testset_size") or 40   # 【B】null → 演示规模，明确标注
    specs = ["M8", "M8×30", "M10", "M6", "M12"]
    materials = ["不锈钢", "碳钢"]
    rows = []
    for i in range(size):
        spec, mat = specs[i % len(specs)], materials[i % len(materials)]
        qty = 1000 * (1 + i % 5)
        days = [7, 14, 14, 21][i % 4]
        phrase = "两周内到货" if days == 14 else (f"{days} 天内到货")
        rows.append({
            "id": f"q-{i:04d}",
            "raw_query": f"帮我问下 {spec} {mat}螺栓 {qty} 个，{phrase}",
            "golden": {"category": "紧固件/螺栓", "spec": spec, "quantity": qty,
                       "deadline_days": days, "material": mat},
        })
    holdout = cfg.get("eval_holdout_ratio")
    if isinstance(holdout, str) and ":" in holdout:
        a, b = holdout.split(":")
        test_ratio = float(b) / (float(a) + float(b)) if float(a) + float(b) else 0.2
    else:
        test_ratio = 0.2     # 【C】演示值；【B】8:2 待换
    cut = int(len(rows) * (1 - test_ratio))
    return {"rows": rows, "train": rows[:cut], "test": rows[cut:],
            "stratified_by": "品类分层（演示）", "holdout_ratio_b": holdout,
            "kappa_b": cfg.get("eval_agreement_kappa"),
            "frozen": True, "isolated_from_tuning": True,
            "note": "程序化演示集，非 500 条人工改写/双人标注实测集"}


def field_level_scores(rows: list[dict], adapter=None) -> dict:
    """【A】字段级 F1 / 字段级准确率（正确字段数 ÷ 应抽取字段总数），整单全对率分开报。"""
    adapter = adapter or QwenStructuredOutput()
    correct = total = whole = 0
    for r in rows:
        try:
            out = parse_requirement(r["raw_query"], adapter)["fields"]
        except Exception:
            out = {}
        hit = 0
        for k in GOLDEN_FIELDS:
            total += 1
            if str(out.get(k)) == str(r["golden"][k]):
                correct += 1
                hit += 1
        if hit == len(GOLDEN_FIELDS):
            whole += 1
    return {"field_level_accuracy": round(correct / total, 4) if total else None,
            "whole_order_accuracy": round(whole / len(rows), 4) if rows else None,
            "correct_fields": correct, "total_fields": total,
            "caliber": "字段级，非整单全对率；离线机制演示，不是 91%/78% 实测口径"}


def gray_control(testset: dict) -> dict:
    """【A】灰度对照：基线正则 + 规则模板 vs structured output adapter，同一留出集对比。"""
    def baseline(q):
        import re
        m = re.search(r"M\s*\d+(?:×\d+)?", q or "")
        return {"spec": m.group(0) if m else None, "quantity": None, "deadline_days": None}
    b_correct = sum(1 for r in testset["test"] if baseline(r["raw_query"])["spec"] == r["golden"]["spec"])
    return {"baseline": "正则 + 规则模板", "candidate": "Qwen3-8B structured output（队友模块，本人接住）",
            "baseline_spec_hits": b_correct, "on_same_holdout": True,
            "candidate_scores": field_level_scores(testset["test"]),
            "note": "基线 62.4% 是【A】口径，本对照只验机制，不报实测基线数字"}


def measure_sync_stage(n_runs: int = 5) -> dict:
    """【A】P99 计时起点按第 11 章：接单 → parse → ... → report 渲染完成，
    不含供应商回价等待；17s 是同步阶段模型侧耗时，不是端到端。
    【B】计时起止点待确认；离线复刻只测机制耗时分布，不作为实测口径。"""
    durations = []
    for i in range(n_runs):
        t0 = time.perf_counter()
        parse_requirement(f"M8 不锈钢螺栓 {1000 * (i + 1)} 个，两周内到货")
        durations.append((time.perf_counter() - t0) * 1000)
    s = sorted(durations)
    p99 = s[min(len(s) - 1, int(len(s) * 0.99))]
    return {"p99_ms": round(p99, 3), "samples": len(durations),
            "start": "接单后进入 parse 节点", "end": "同步阶段确定性计算完成（不含回价等待）",
            "model_side_17s": "【A】口径，不是端到端；离线不产出该实测数字",
            "three_minutes_account": "180s = 模型侧约 17s + 检索/归一化/单据渲染等确定性计算；不含回价等待",
            "timing_boundaries_b": "TODO【B】计时起止点待确认"}


def backtest_reconcile() -> dict:
    """【A】500 单回测口径对账（程序化，不虚构实测数字）：
    覆盖率 12 家→16 家 = 相对 +35%（分母是符合资质的供应商数）；
    复核率 100%→15%（15% 是异常单占比，绝对下降 85 点）。
    【B】500 单 / 误报率 12% 为补全待换，config 留 null + TODO。
    """
    manual, system = 12, 16
    rel = (system - manual) / manual
    return {
        "coverage": {"manual_list": manual, "system": system,
                     "relative_improvement_a": 0.35,   # 【A】材料口径：相对 +35%（约数）
                     "precise_ratio_12_to_16": round(rel, 4),
                     "denominator": "符合资质的供应商数（不是 8000 家）",
                     "caliber": "相对提升，不是绝对 35 个点；12→16 精确比值 33.3%，材料按约数表述 +35%"},
        "review_rate": {"before": 1.0, "after": 0.15,
                        "meaning": "15% 是异常单占比；从每单全量核对收敛到仅异常触发",
                        "absolute_drop_points": 85},
        "anomaly_flag_rate": "标红项全部转人工、不自动定标；标红率与复核率不是同一个数",
        "false_positive_rate_b": config.get_config().get("eval_false_positive_rate"),
        "backtest_orders_b": config.get_config().get("eval_backtest_orders"),
        "online_stat_window_b": config.get_config().get("online_stat_window"),
        "note": "口径公式对账，非线上实测；【B】值明确标注待换，不以补全值冒充实测",
    }


def build_report() -> dict:
    ts = frozen_testset()
    return {"frozen_testset": {k: v for k, v in ts.items() if k != "rows"},
            "gray_control": gray_control(ts),
            "p99_timing": measure_sync_stage(),
            "backtest_reconcile": backtest_reconcile(),
            "b_todo": [k for k, v in config.get_config().items() if k.startswith("eval_") or k == "online_stat_window"],
            "disclaimer": "全部为程序化样例 / 口径对账 / 离线机制演示，不是真实业务数据或实测数字"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "eval" / "eval_report.json"))
    args = ap.parse_args()
    rep = build_report()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("步骤12-13 | 评测报告:", out)
    print(json.dumps({k: rep[k] for k in ("gray_control", "backtest_reconcile")},
                     ensure_ascii=False, indent=2, default=str)[:1600])


if __name__ == "__main__":
    main()
