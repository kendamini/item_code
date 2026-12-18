"""步骤 2（手册 13.1②）：程序化生成样例数据。

【规模自洽口径】【A】：8000 家供应商、20 万可供给 SKU、supplier_sku 多对多，
资质（含几条**已过期**用于验硬约束）、阶梯价报价、近 12 个月历史成交价。
数据全部由确定性规则生成，**不是真实业务数据、不是实测数字**；仅用于跑通机制与评测集配额。

用法: python -m scripts.seed_data [--scale small|full] [--write-pg] [--stats-out PATH]
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

from app import config

ROOT = Path(__file__).resolve().parent.parent
REGIONS = ["华东", "华中", "华南", "华北", "西南"]
SPECS = ["M6", "M8", "M8×30", "M10", "M12", "M16", "M20"]
MATERIALS = ["不锈钢", "碳钢", "镀锌"]
CATEGORY = "紧固件/螺栓"


def generate(scale: str = "full", seed: int = 20260601) -> dict:
    """确定性生成：full = 8000 家 / 20 万 SKU 的规模量级；small = 样例子集（快速验收）。"""
    rng = random.Random(seed)
    n_sup = 8000 if scale == "full" else 200
    n_sku = 200000 if scale == "full" else 2000
    skus = []
    for i in range(n_sku):
        spec = SPECS[i % len(SPECS)]
        skus.append({
            "sku_id": i + 1, "category_path": CATEGORY, "spec": spec,
            "material": MATERIALS[i % len(MATERIALS)],
            "name": f"{spec} {MATERIALS[i % len(MATERIALS)]}六角头螺栓",
            "alias": [f"{spec} 螺丝"], "unit": "个",
            "updated_at": "2026-06-01T00:00:00+08:00",
        })
    suppliers = []
    qualifications = []
    supplier_sku = []
    quotes = []
    qid = 0
    for i in range(1, n_sup + 1):
        suppliers.append({
            "supplier_id": i, "name": f"样例供应商-{i:05d}", "region": REGIONS[i % len(REGIONS)],
            "max_payment_days": [30, 45, 60, 90][i % 4],
            "performance_score": round(0.4 + (i % 60) / 100, 2),
            "updated_at": "2026-06-01T00:00:00+08:00",
        })
        # 约 1% 资质过期：验「有效期 >= 交付日」硬约束（small 规模也要能覆盖该验收项）
        expired = (i % 97 == 0)
        qualifications.append({
            "qualification_id": i, "supplier_id": i, "qual_type": "ISO9001",
            "category_path": CATEGORY, "valid_from": "2024-01-01",
            "valid_to": "2025-01-01" if expired else "2027-06-30",
            "version": 1, "is_expired": expired,
            "updated_at": "2026-06-01T00:00:00+08:00",
        })
        # 每家供 25 个 SKU（多对多）；其中 1/50 标 partial 部分可供
        for k in range(25):
            sku_id = rng.randint(1, n_sku)
            supplier_sku.append({
                "supplier_id": i, "sku_id": sku_id,
                "supply_scope": "partial" if i % 50 == 0 else "full",
                "updated_at": "2026-06-01T00:00:00+08:00",
            })
            # 阶梯价：按本次数量取对应档位，不能取最低档
            for tier, min_qty in enumerate([1, 1000, 5000]):
                qid += 1
                quotes.append({
                    "quote_id": qid, "supplier_id": i, "sku_id": sku_id,
                    "min_qty": min_qty,
                    "unit_price": round(6.0 + (i % 40) * 0.1 - tier * 0.3, 4),
                    "tax_included": bool(i % 2), "tax_rate": 0.13,
                    "freight": 200.0 if i % 3 == 0 else 0.0,
                    "payment_days": [30, 60, 7][i % 3],
                    "lead_days": 7 + i % 10,
                    "valid_from": "2026-01-01T00:00:00+08:00",
                    "valid_to": "2027-01-01T00:00:00+08:00",
                    "updated_at": "2026-06-01T00:00:00+08:00",
                })
    # 近 12 个月历史成交价（已归一化到同口径），每 SKU 3 条按量加权
    price_history = []
    pid = 0
    base = date(2026, 6, 1)
    for sku in skus[: min(n_sku, 4000)]:
        for k in range(3):
            pid += 1
            price_history.append({
                "id": pid, "sku_id": sku["sku_id"],
                "deal_price": round(6.0 + (sku["sku_id"] % 20) * 0.1 + k * 0.05, 4),
                "deal_qty": 1000 * (k + 1),
                "deal_at": (base - timedelta(days=30 * (k + 1))).isoformat() + "T00:00:00+08:00",
            })
    return {"scale": scale, "suppliers": suppliers, "skus": skus,
            "supplier_sku": supplier_sku, "qualifications": qualifications,
            "quotes": quotes, "price_history": price_history}


def summarize(data: dict) -> dict:
    return {
        "scale": data["scale"],
        "supplier_count": len(data["suppliers"]),
        "sku_count": len(data["skus"]),
        "supplier_sku_docs": len(data["supplier_sku"]),
        "expired_qualifications": sum(1 for q in data["qualifications"] if q["is_expired"]),
        "quote_tiers": len(data["quotes"]),
        "price_history_rows": len(data["price_history"]),
        "note": "程序化样例，非真实业务数据 / 非实测数字",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", choices=["small", "full"], default="small")
    ap.add_argument("--write-pg", action="store_true")
    ap.add_argument("--stats-out", default=str(ROOT / "eval" / "seed_stats.json"))
    args = ap.parse_args()
    data = generate(args.scale)
    stats = summarize(data)
    out = Path(args.stats_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print("步骤2 | 样例数据统计:", json.dumps(stats, ensure_ascii=False))
    if args.write_pg:
        # 【A】参数化批量写入，工具内部不接受自由 SQL；全部表落库，供 supplier_sku_view 与同步任务读取
        from datetime import datetime
        from app.db import PostgresRepository
        repo = PostgresRepository(config.get_config()["pg_dsn"])
        with repo._conn() as c, c.cursor() as cur:
            cur.executemany("""INSERT INTO supplier(supplier_id,name,region,max_payment_days,performance_score)
                               VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            [(s["supplier_id"], s["name"], s["region"],
                              s["max_payment_days"], s["performance_score"]) for s in data["suppliers"]])
            cur.executemany("""INSERT INTO sku(sku_id,category_path,spec,material,name,alias,unit)
                               VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            [(s["sku_id"], s["category_path"], s["spec"], s["material"],
                              s["name"], s["alias"], s["unit"]) for s in data["skus"]])
            cur.executemany("""INSERT INTO supplier_sku(supplier_id,sku_id,supply_scope)
                               VALUES(%s,%s,%s) ON CONFLICT DO NOTHING""",
                            [(r["supplier_id"], r["sku_id"], r["supply_scope"])
                             for r in data["supplier_sku"]])
            cur.executemany("""INSERT INTO qualification(qualification_id,supplier_id,qual_type,
                               category_path,valid_from,valid_to,version,is_expired)
                               VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT (qualification_id) DO UPDATE
                               SET valid_to=EXCLUDED.valid_to, is_expired=EXCLUDED.is_expired""",
                            [(q["qualification_id"], q["supplier_id"], q["qual_type"], q["category_path"],
                              date.fromisoformat(q["valid_from"]), date.fromisoformat(q["valid_to"]),
                              q["version"], q["is_expired"]) for q in data["qualifications"]])
            cur.executemany("""INSERT INTO quote(quote_id,supplier_id,sku_id,min_qty,unit_price,
                               tax_included,tax_rate,freight,payment_days,lead_days,valid_from,valid_to)
                               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            [(q["quote_id"], q["supplier_id"], q["sku_id"], q["min_qty"], q["unit_price"],
                              q["tax_included"], q["tax_rate"], q["freight"], q["payment_days"], q["lead_days"],
                              datetime.fromisoformat(q["valid_from"]), datetime.fromisoformat(q["valid_to"]))
                             for q in data["quotes"]])
            cur.executemany("""INSERT INTO price_history(id,sku_id,deal_price,deal_qty,deal_at)
                               VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            [(r["id"], r["sku_id"], r["deal_price"], r["deal_qty"],
                              datetime.fromisoformat(r["deal_at"])) for r in data["price_history"]])
        print("步骤2 | 已写 PG（supplier/sku/supplier_sku/qualification/quote/price_history 全表批量）")


if __name__ == "__main__":
    main()
