"""条件边纯函数 7 组用例（手册 5.3 / 12.5 / 验收要求）。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import state_and_graph as sg


class TestConditionEdges(unittest.TestCase):
    def test_seven_cases(self):
        for state, expected in sg.CONDITION_EDGE_CASES:
            fn = (sg.route_after_parse if "missing_fields" in state
                  else sg.route_after_retrieve if "recall_count" in state
                  else sg.route_after_compare)
            with self.subTest(state=state):
                self.assertEqual(fn(state), expected)

    def test_retry_upper_bound(self):
        # 回退上限 2 次，超过转人工
        self.assertEqual(sg.route_after_parse({"missing_fields": ["spec"], "retry_count": 1}), "clarify")
        self.assertEqual(sg.route_after_parse({"missing_fields": ["spec"], "retry_count": 2}), "human_input")
        self.assertEqual(sg.route_after_parse({"missing_fields": ["spec"], "retry_count": 3}), "human_input")
        self.assertEqual(sg.route_after_retrieve({"recall_count": 7, "retry_count": 1}), "relax")
        self.assertEqual(sg.route_after_retrieve({"recall_count": 7, "retry_count": 2}), "human_input")

    def test_pure_functions_no_model(self):
        # 判定必须是纯函数 + 布尔字段，不能交给模型裁量；同输入同输出、不改入参
        s = {"recall_count": 7, "retry_count": 0}
        before = dict(s)
        self.assertEqual(sg.route_after_retrieve(s), sg.route_after_retrieve(s))
        self.assertEqual(s, before)
        self.assertEqual(sg.route_after_compare({"anomaly_flags": []}), "report")
        self.assertEqual(sg.route_after_compare({"anomaly_flags": [{"x": 1}]}), "human_review")

    def test_config_thresholds(self):
        self.assertEqual((sg.MAX_RETRY, sg.MIN_RECALL, sg.TOP_K), (2, 8, 20))


if __name__ == "__main__":
    unittest.main()
