"""归一化纯函数与异常检测单测（手册 9.2 / 9.3 / 12.5）。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import normalize as n


class TestNormalize(unittest.TestCase):
    def test_92_canonical_example(self):
        """验收：C 因交期 21 天 > 14 天被淘汰、A ≈ 42,230 排第一、B ≈ 44,830。"""
        out = n.rank(n.QUOTES, quantity=5000, r=n.CAPITAL_RATE_R, lead_limit=14)
        ids = [x["supplier_id"] for x in out]
        self.assertNotIn("C", ids)                       # 交期硬约束，不是扣分项
        self.assertEqual(ids[0], "A")
        self.assertAlmostEqual(out[0]["present_value"], 42230, delta=5)
        self.assertAlmostEqual(out[1]["present_value"], 44830, delta=5)
        self.assertLess(out[0]["present_value"], out[1]["present_value"])

    def test_sort_before_is_filter(self):
        # 排序前先过滤：交期超限 / 资质过期都返回 None
        q = {"supplier_id": "X", "unit_price": 1.0, "tax_included": True,
             "payment_days": 30, "lead_days": 21, "min_qty": 1}
        self.assertIsNone(n.normalize(q, 5000, 0.08, 14))
        q["lead_days"] = 10
        q["qual_expired"] = True
        self.assertIsNone(n.normalize(q, 5000, 0.08, 14))

    def test_tax_freight_discount_modes(self):
        q = {"supplier_id": "B", "unit_price": 8.0, "tax_included": False,
             "tax_rate": 0.13, "freight": 200, "payment_days": 60,
             "lead_days": 14, "min_qty": 1}
        c = n.normalize(q, 5000, 0.08, 14, "compound")
        self.assertAlmostEqual(c["unit_incl_tax"], 9.04, places=2)
        self.assertAlmostEqual(c["total_incl_tax"], 45400, places=2)
        lin = n.normalize(q, 5000, 0.08, 14, "linear")   # 保留线性开关
        self.assertNotEqual(c["present_value"], lin["present_value"])
        # 线性近似 1+r*D/365 的分母大于幂次 (1+r)^(D/365)，折现后现值更小
        self.assertLess(lin["present_value"], c["present_value"])

    def test_pick_tier(self):
        rows = [{"min_qty": 1, "unit_price": 9.0}, {"min_qty": 1000, "unit_price": 8.0},
                {"min_qty": 5000, "unit_price": 7.5}, {"min_qty": 10000, "unit_price": 6.0}]
        # 按本次数量取对应档位，不能取到不满足数量的最低价档
        self.assertEqual(n.pick_tier(rows, 5000)["min_qty"], 5000)
        self.assertIsNone(n.pick_tier(rows, 0))

    def test_anomaly_up_down_and_missing_baseline(self):
        rows = n.QUOTES[:2]
        norm = [n.normalize(q, 5000, 0.08, 14) for q in rows]
        for x, q in zip(norm, rows):
            x["sku_id"] = "S1"
        high = {"avg_price": 6.2, "deals": [{"deal_price": 6.1}, {"deal_price": 6.2},
                                            {"deal_price": 6.4}], "baseline": "ok"}
        flags, table = n.detect_anomalies(norm, {"S1": high}, 5000, 0.30)
        self.assertTrue(flags)                            # 涨也标
        self.assertIn("历史均价", flags[0]["reason"])
        self.assertIn("近 3 次成交价", flags[0]["reason"])
        low = {"avg_price": 20.0, "deals": [{"deal_price": 20.0}], "baseline": "ok"}
        flags2, _ = n.detect_anomalies(norm, {"S1": low}, 5000, 0.30)
        self.assertTrue(flags2 and all(f["direction"] == "偏低" for f in flags2))  # 跌也标
        _, table3 = n.detect_anomalies(norm, {"S1": None}, 5000, 0.30)
        self.assertTrue(all(t["anomaly"] == "缺基准" for t in table3))   # 缺基准不猜均价
        self.assertIn("不猜均价", table3[0]["anomaly_basis"])
        flags3, _ = n.detect_anomalies(norm, {"S1": {"baseline": "缺基准"}}, 5000, 0.30)
        self.assertEqual(flags3, [])

    def test_r_change_affects_rank(self):
        # r 变更影响排序（配置项，不硬编码在图里）
        a = n.rank(n.QUOTES, 5000, 0.03, 14)
        b = n.rank(n.QUOTES, 5000, 0.20, 14)
        self.assertNotEqual(a[0]["present_value"], b[0]["present_value"])


if __name__ == "__main__":
    unittest.main()
