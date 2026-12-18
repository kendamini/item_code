"""小规模程序化样例（仅用于 MOCK_MODE=1 的离线验收与机制演示）。

对应手册 13.1 步骤 2 / 13.2 验收清单：数据全部由代码按规则生成，规模自洽，
**不是真实业务数据、不是实测数字**。大规模 8000 家 / 20 万 SKU 由 scripts/seed_data.py 生成。

覆盖的验收构造：
  - 规格 keyword term：M8×30 与 M10 是不同 SKU，term 精确匹配互不召回；
  - 同义词：别名含「螺丝」，靠 analysis/sku_synonym.txt 词典兜住；
  - 资质硬约束：3 家 qual_expired=true / valid_to 早于交付日，filter 阶段排除；
  - 交期硬约束：一家 lead_days=21 > 14，归一化前置过滤淘汰；
  - 30% 标红与「缺基准」：SKU 有/无历史成交价两种；
  - Top20 供应商粒度：候选 > 20 家供应商，每家带可供物料/资质快照/账期。
"""
from __future__ import annotations

from datetime import date, timedelta

CATEGORY = "紧固件/螺栓"
DELIVERY_DATE = "2026-07-01"       # 交付日：交期规则换算出的绝对日期（规则算，不让模型算）
LEAD_LIMIT = 14                    # 交期硬约束天数（= deadline_days）


def _sku(sku_id, spec, name, alias, material="不锈钢", unit="个"):
    return {
        "sku_id": sku_id,
        "category_path": CATEGORY,
        "spec": spec,
        "material": material,
        "name": name,
        "alias": alias,
        "unit": unit,
    }


def build_demo_fixtures() -> dict:
    skus = [
        _sku("S-M8X30", "M8×30", "M8×30 不锈钢六角头螺栓 A2-70", ["M8×30 不锈钢螺丝", "不锈钢螺栓"]),
        _sku("S-M8", "M8", "M8 不锈钢螺栓", ["M8 不锈钢螺丝"]),
        _sku("S-M10", "M10", "M10 不锈钢六角头螺栓", ["M10 不锈钢螺丝"]),
        _sku("S-NOHIST", "M6", "M6 不锈钢螺栓", ["M6 螺丝"]),   # 无历史均价 → 缺基准
    ]
    sku_by_id = {s["sku_id"]: s for s in skus}

    regions = ["华东", "华中", "华南", "华北"]
    suppliers = []
    qualifications = []
    docs = []
    quotes = []
    qid = 0
    # 44 家供应商（保证地域 filter 后仍能聚合成正好 Top20 家供应商）：
    # 3 家资质过期（编号 5/11/19），1 家交期 21 天（编号 7）
    expired_ids = {5, 11, 19}
    slow_lead_ids = {7}
    for i in range(1, 45):
        sid = str(i)
        region = regions[(i - 1) % 4]
        max_payment_days = [30, 45, 60, 90][(i - 1) % 4]
        perf = round(0.5 + (i % 10) * 0.05, 2)
        suppliers.append({
            "supplier_id": sid, "name": f"样例供应商-{i:02d}", "region": region,
            "max_payment_days": max_payment_days, "performance_score": perf,
        })
        expired = i in expired_ids
        valid_to = "2025-01-01" if expired else "2027-06-30"
        qualifications.append({
            "qualification_id": i, "supplier_id": sid, "qual_type": "ISO9001",
            "category_path": CATEGORY, "valid_from": "2024-01-01", "valid_to": valid_to,
            "version": 1, "is_expired": expired,
        })
        # 每家供 2 个 SKU（其中一家「部分可供」），文档粒度 = 供应商 × 可供物料
        supplied = ["S-M8X30", "S-M8", "S-M10"] if i != 3 else ["S-M8X30"]
        for sku_id in supplied:
            s = sku_by_id[sku_id]
            lead_days = 21 if i in slow_lead_ids else (7 + i % 7)
            qid += 1
            quotes.append({
                "quote_id": qid, "supplier_id": sid, "sku_id": sku_id,
                "min_qty": 1, "unit_price": round(8.0 + (i % 8) * 0.1, 4),
                "tax_included": i % 2 == 0, "tax_rate": 0.13,
                "freight": 200.0 if i % 3 == 0 else 0.0,
                "payment_days": [30, 60, 7][i % 3], "lead_days": lead_days,
                "valid_from": "2026-01-01T00:00:00+08:00",
                "valid_to": "2027-01-01T00:00:00+08:00",
            })
            docs.append({
                "doc_id": f"{sid}:{sku_id}",
                "supplier_id": sid, "sku_id": sku_id,
                "category_path": CATEGORY, "spec": s["spec"], "material": s["material"],
                "name": s["name"], "alias": s["alias"],
                "qual_types": ["ISO9001"], "qual_valid_to": valid_to,
                "qual_expired": expired, "cover_category": CATEGORY,
                "max_payment_days": max_payment_days, "region": region,
                "lead_days": lead_days, "performance_score": perf,
                "price_snapshot": round(8.0 + (i % 8) * 0.1, 2),
                "supply_scope": "partial" if i == 3 else "full",
                "updated_at": "2026-06-01T00:00:00+08:00",
            })

    # 历史成交价：同规格、近 12 个月、按采购量加权、已归一化到同口径（用于异常检测基准）
    price_history = []
    pid = 0
    base = date(2026, 6, 1)
    for sku_id, prices in {
        "S-M8X30": [(6.1, 5000), (6.2, 3000), (6.4, 8000)],
        "S-M8": [(6.3, 4000), (6.5, 6000)],
        "S-M10": [(7.8, 2000), (8.0, 4000)],
        # S-NOHIST 故意不造 → 「缺基准」，不猜均价
    }.items():
        for k, (p, qty) in enumerate(prices):
            pid += 1
            price_history.append({
                "id": pid, "sku_id": sku_id, "deal_price": p, "deal_qty": qty,
                "deal_at": (base - timedelta(days=30 * (k + 1))).isoformat() + "T00:00:00+08:00",
            })

    return {
        "skus": skus, "suppliers": suppliers, "supplier_sku": docs,
        "qualifications": qualifications, "quotes": quotes,
        "price_history": price_history,
    }
