"""比价归一化纯函数 + 9.2 现场算例自测
对应主文档 9.2。【A】公式与算例；【C】代码骨架。

归一化三步：含税 → 加运费摊薄 → 账期折现；排序前先过滤。

【核对发现】材料中账期折现公式并存两套：
  - 04 重点项目 / 05 题库 Q52/Q53（主流）：现值 = 总价 / (1 + r)^(账期天数/365)
  - 08 精讲详答：报价 / (1 + r×D/365)（线性近似）
r 是配置项不硬编码，材料里标【填：采购顾问/财务给】。用幂次公式 + r=8% 可精确复现
04 的原算例（A ≈ 42,230、B ≈ 44,830），而 05 Q53 举例恰好吃 r=8%，故默认取这一套。
上场前按真实 r 与公式定死一个，不要把两套混着讲。
数值由代码计算，模型只解释、不参与算术。
"""

TAX_RATE = 0.13  # 13% 增值税【A】算例口径
CAPITAL_RATE_R = 0.08  # 【核对推定】材料算例隐含值，非实测；对应主文档 9.2


def discount(total: float, days: int, r: float, mode: str = "compound") -> float:
    if mode == "linear":                       # 08 精讲详答的线性近似写法
        return total / (1 + r * days / 365)
    return total / (1 + r) ** (days / 365)    # 04/05 主流幂次写法（默认）


def normalize(quote_row: dict, quantity: int, r: float, lead_limit: int, discount_mode: str = "compound"):
    """返回归一化结果；不满足硬约束返回 None（排序前先过滤）。"""
    if quote_row["lead_days"] > lead_limit:       # 交期硬约束，不是扣分项
        return None
    if quote_row.get("qual_expired"):              # 资质过期直接排除
        return None

    unit = (quote_row["unit_price"] * (1 + quote_row.get("tax_rate", TAX_RATE))
            if not quote_row["tax_included"] else quote_row["unit_price"])
    total = unit * quantity + (quote_row.get("freight") or 0)
    present = discount(total, quote_row["payment_days"], r, discount_mode)

    return {
        "supplier_id": quote_row["supplier_id"],
        "unit_incl_tax": round(unit, 4),
        "total_incl_tax": round(total, 2),
        "present_value": round(present, 2),
        "tier": quote_row.get("min_qty"),
        "payment_days": quote_row["payment_days"],
        "detail": {                                # 可解释：每一项计算过程可见
            "含税换算": round(unit, 4),
            "运费": quote_row.get("freight") or 0,
            "账期折现天数": quote_row["payment_days"],
            "资金成本率 r": r,
        },
    }


def pick_tier(quote_rows: list, quantity: int):
    """阶梯价：取能满足该数量的最低单价档位，并在对比表标出用的是哪一档。"""
    valid = [q for q in quote_rows if q["min_qty"] <= quantity]
    return min(valid, key=lambda q: q["unit_price"]) if valid else None


def rank(quote_rows: list, quantity: int, r: float, lead_limit: int):
    results = [normalize(q, quantity, r, lead_limit) for q in quote_rows]
    return sorted([x for x in results if x is not None], key=lambda x: x["present_value"])


# ---------------- 9.3 异常检测（30% 标红）【A 口径，函数由本人接住归一化结果后落地】 ----------------
# 【A】均价口径：同规格、近 12 个月、按采购量加权、与归一化后同口径的均价（含税/运费/账期先归一再比）。
# 【A】30% 是业务兜底值（队友/采购顾问定的业务阈值，不是技术参数），走配置项、按品类可配；
#      叠加历史波动 P95/P5 分位数自适应；**涨和跌都标**；标红要给依据（历史均价、近几次成交价）。
# 【A】缺基准不猜一个均价：价格库没有该规格历史均价 → 跳过异常检测，只输出归一化排序并标注「缺基准」。
# 【A】标红项全部转人工、不自动定标：由 route_after_compare 条件边进 human_review（interrupt）。

def _percentile(values, p):
    """线性插值分位数（P95/P5 自适应用）。"""
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def detect_anomalies(normalized_rows: list, baselines: dict, quantity: int,
                     threshold: float = 0.30):
    """返回 (anomaly_flags, compare_table)。

    normalized_rows: rank()/normalize() 的结果，可带 sku_id 字段（由调用方注入）。
    baselines: {sku_id: price_library 返回的基准 dict 或 None}。
    """
    flags = []
    table = []
    for row in normalized_rows:
        item = dict(row)
        sku_id = row.get("sku_id")
        base = baselines.get(sku_id) if baselines else None
        unit_present = row["present_value"] / quantity if quantity else row["present_value"]
        if not base or base.get("avg_price") in (None, 0) or base.get("baseline") == "缺基准":
            # 【A】缺基准：跳过异常检测，标注「缺基准」，不让模型补数值
            item["anomaly"] = "缺基准"
            item["anomaly_basis"] = "价格库无该规格历史均价，跳过异常检测，不猜均价"
            table.append(item)
            continue
        avg = float(base["avg_price"])
        deviation = (unit_present - avg) / avg
        deals = [float(d["deal_price"]) for d in base.get("deals", []) if d.get("deal_price")]
        p95 = _percentile(deals, 0.95)
        p5 = _percentile(deals, 0.05)
        recent = sorted(deals, reverse=True)[:3]
        adaptive = ""
        if p95 is not None and p5 is not None and len(deals) >= 5:
            adaptive = f"；历史波动 P95≈{p95:.2f} / P5≈{p5:.2f} 自适应参考"
        item["historical_avg_price"] = avg
        item["unit_present_value"] = round(unit_present, 4)
        item["deviation"] = round(deviation, 4)
        item["recent_3_deals"] = recent
        if abs(deviation) >= threshold:
            direction = "偏高" if deviation > 0 else "偏低"
            basis = (f"供应商 {row['supplier_id']} 归一化后单价 {unit_present:.2f} 元/件，"
                     f"比该 SKU 历史均价 {avg:.2f} 元{direction} {abs(deviation) * 100:.0f}%，"
                     f"参考近 3 次成交价 {recent}{adaptive}")
            item["anomaly"] = direction
            item["anomaly_basis"] = basis
            flags.append({
                "supplier_id": row["supplier_id"], "sku_id": sku_id,
                "type": "价格异常", "direction": direction,
                "deviation": round(deviation, 4),
                "reason": basis,
                "severity": "high" if abs(deviation) >= 0.5 else "mid",
                "historical_avg_price": avg, "recent_3_deals": recent,
            })
        else:
            item["anomaly"] = None
        table.append(item)
    return flags, table


def rank_and_flag(quote_rows: list, quantity: int, r: float, lead_limit: int,
                  baselines: dict | None = None, threshold: float = 0.30,
                  discount_mode: str = "compound"):
    """排序前先过滤（交期/资质过期）→ 归一化排序 → 异常检测；标红交给条件边转人工。"""
    results = []
    for q in quote_rows:
        n = normalize(q, quantity, r, lead_limit, discount_mode)
        if n is not None:
            n["sku_id"] = q.get("sku_id")
            results.append(n)
    results.sort(key=lambda x: x["present_value"])
    flags, table = detect_anomalies(results, baselines or {}, quantity, threshold)
    return {"ranked": results, "anomaly_flags": flags, "compare_table": table}


# ---------------- 9.2 现场算例（可直接 python normalize.py 自测） ----------------
QUOTES = [
    {"supplier_id": "A", "unit_price": 8.5, "tax_included": True,  "freight": 0,   "payment_days": 30, "lead_days": 10, "min_qty": 1},
    {"supplier_id": "B", "unit_price": 8.0, "tax_included": False, "freight": 200, "payment_days": 60, "lead_days": 14, "min_qty": 1},
    {"supplier_id": "C", "unit_price": 7.8, "tax_included": False, "freight": 0,   "payment_days": 30, "lead_days": 21, "min_qty": 1},
]

if __name__ == "__main__":
    out = rank(QUOTES, quantity=5000, r=CAPITAL_RATE_R, lead_limit=14)
    print("默认口径：幂次折现 + r=8%（材料算例隐含值）")
    print("C 交期 21 天 > 14 天，应被淘汰：", "C" not in [x["supplier_id"] for x in out])
    for x in out:
        print(x["supplier_id"], "含税单价", x["unit_incl_tax"],
              "到厂总成本", x["total_incl_tax"], "折现后", x["present_value"])
    assert out[0]["supplier_id"] == "A"
    assert abs(out[0]["present_value"] - 42230) < 5, "A 应复现材料算例 ≈42,230"
    assert abs(out[1]["present_value"] - 44830) < 5, "B 应复现材料算例 ≈44,830"
    print("通过：精确复现 04 原算例，A 排第一，比 B 低约 2600 元；B 单价看着便宜归一化后反而贵")
