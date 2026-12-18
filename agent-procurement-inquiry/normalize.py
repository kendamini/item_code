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
