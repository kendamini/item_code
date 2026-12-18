"""13.2 验收清单对应的机制单测（手册第 5/6/7/8/9/10/12 章）。

边界用例集 4 类：字段缺失、候选为空、报价全为空、工具超时，每种一条专门回归。
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import state_and_graph as sg
from app import config, gateway, retrieval, tools
from app.db import InMemoryRepository
from app.demo_fixtures import build_demo_fixtures
from app.fields import QwenStructuredOutput, derive_qualifications, parse_requirement
from app.offline_graph import Command
from app.recovery import (check_completeness, make_idem_key,
                         receive_quote_with_idempotency, resume_semantics)


def fresh_gateway():
    repo = InMemoryRepository(build_demo_fixtures())
    gw = gateway.ToolGateway(repo, tools_spec=__import__("json").loads(
        (ROOT / "mcp_tools.json").read_text(encoding="utf-8")))
    tools.register_tools(gw, repo)
    return gw, repo


class TestParsing(unittest.TestCase):
    def test_five_fields_and_rule_derived_quals(self):
        p = parse_requirement("M8 不锈钢螺栓 5000 个，两周内到货")
        f = p["fields"]
        self.assertEqual(f["category"], "紧固件/螺栓")
        self.assertEqual(f["spec"], "M8")
        self.assertEqual(f["quantity"], 5000)
        self.assertEqual(f["deadline_days"], 14)
        self.assertEqual(f["material"], "不锈钢")
        self.assertEqual(f["missing_fields"], [])
        self.assertEqual(f["qualifications"], derive_qualifications("紧固件/螺栓"))
        self.assertNotIn("price", f)                 # 需求字段里没有价格
        self.assertTrue(p["qualifications_derived_by_rule"])
        self.assertIsNotNone(p["delivery_date"])       # 交期换算绝对交付日由规则算

    def test_missing_fields_explicit(self):
        p = parse_requirement("随便看看")
        self.assertTrue(p["fields"]["missing_fields"])   # 显式返回而不是留空


class TestGraphFlow(unittest.TestCase):
    def _app(self):
        return sg.build_app()

    def _init(self, raw="M8 不锈钢螺栓 5000 个，两周内到货", **kw):
        s = {"raw_query": raw, "fields": {}, "candidates": [], "quotes": [],
             "anomaly_flags": [], "retry_count": 0, "stage": "init",
             "thread_id": "t-test", "recall_count": 0, "missing_fields": []}
        s.update(kw)
        return s

    def test_clarify_third_fallback_to_human(self):
        # 缺字段输入 → clarify；采购员未补答，第 3 次回退转人工录入（上限 2 次）
        app = self._app()
        r = app.invoke(self._init(raw="螺栓 一批", thread_id="t-clarify", clarify_answers={}),
                       {"configurable": {"thread_id": "t-clarify"}})
        st = r["state"]
        self.assertEqual(st["stage"], "human_input")
        self.assertIn("clarify", r["executed"])
        self.assertEqual(st["retry_count"], 2)

    def test_recall_seven_goes_relax_node(self):
        # 召回 7 家 → relax 放宽地域/品类；需求字段不变、资质硬约束不放宽
        from app import nodes
        s = {"fields": {"category": "紧固件/螺栓", "spec": "M8", "quantity": 5000,
                        "deadline_days": 14, "qualifications": ["ISO9001"]},
             "candidates": [], "recall_count": 7, "retry_count": 0, "relax_step": 0,
             "thread_id": "t-relax", "user_token": None}
        self.assertEqual(sg.route_after_retrieve(s), "relax")
        out = nodes.relax_node(s)
        self.assertEqual(out["relax_step"], 1)
        self.assertEqual(out["retry_count"], 1)
        self.assertTrue(out["demand_unchanged"])
        self.assertFalse(out["hard_constraints_relaxed"])

    def test_anomaly_interrupt_and_resume(self):
        app = self._app()
        cfg = {"configurable": {"thread_id": "t-interrupt"}}
        r = app.invoke(self._init(thread_id="t-interrupt"), cfg)
        self.assertTrue(r.get("__interrupt__"))
        self.assertEqual(r["node"], "human_review")
        self.assertTrue(r["payload"]["params"]["anomaly_flags"])   # 标红给依据
        r2 = app.invoke(Command(resume={"decision": "approve", "reason": "人工复核通过"}), cfg)
        self.assertEqual(r2["status"], "done")
        self.assertEqual(r2["state"]["stage"], "reported")
        self.assertIn("human_review", r2["executed"])

    def test_thread_id_restart_no_replay(self):
        # 杀进程后用同一 thread_id 重载 → 从下个 super-step 继续，不重跑已完成节点、不重复发询价
        from app.api import TaskManager
        mgr = TaskManager(app=self._app())
        out = mgr.submit("M8 不锈钢螺栓 5000 个，两周内到货")
        mgr.run(out["task_id"])
        first = mgr.status(out["task_id"])
        if first["status"] == "waiting_human":
            mgr.resume(out["task_id"])
        repo = mgr.repo
        sent_before = sum(1 for a in repo.action_ledger if a["action"] == "send_inquiry")
        res = mgr.restart(out["task_id"])
        sent_after = sum(1 for a in repo.action_ledger if a["action"] == "send_inquiry")
        self.assertEqual(sent_before, sent_after)        # 不重复发询价
        self.assertIn("external_world_check", res)
        self.assertEqual(res["status"], "done")

    def test_boundary_cases(self):
        """边界用例集 4 类：字段缺失 / 候选为空 / 报价全为空 / 工具超时。"""
        # ① 字段缺失 → clarify
        self.assertEqual(sg.route_after_parse({"missing_fields": ["spec"], "retry_count": 0}), "clarify")
        # ② 候选为空（recall_count=0）→ relax
        self.assertEqual(sg.route_after_retrieve({"recall_count": 0, "retry_count": 0}), "relax")
        # ③ 报价全为空：compare 节点不产出错误单据
        from app import nodes
        out = nodes.compare_node({"candidates": [], "fields": {"quantity": 5000, "deadline_days": 14}})
        self.assertEqual(out["stage"], "compare_empty")
        # ④ 工具超时：结构化错误不抛给 LLM，retryable 可重试
        err = gateway.structured_error("ES_TIMEOUT", "检索超时", retryable=True)
        self.assertEqual(set(err), {"code", "message", "retryable"})


class TestRetrieval(unittest.TestCase):
    def setUp(self):
        self.repo = InMemoryRepository(build_demo_fixtures())
        self.cfg = config.get_config()

    def test_synonym_and_spec_term(self):
        self.assertIn("螺栓", retrieval.expand_query("螺丝"))       # 同义词扩展命中
        dsl = retrieval.build_dsl({"category": "紧固件/螺栓", "spec": "M8×30",
                                   "material": "不锈钢", "quantity": 5000,
                                   "deadline_days": 14, "qualifications": ["ISO9001"]},
                                  "2026-12-31", self.cfg)
        terms = [m["term"]["spec"] for m in dsl["query"]["function_score"]["query"]["bool"]["must"]
                if "term" in m]
        self.assertEqual(terms, ["M8×30"])
        hits = retrieval.InMemorySearcher(self.repo.fetch_documents()).search(dsl)
        self.assertTrue(hits)
        self.assertTrue(all(h["spec"] == "M8×30" for h in hits))     # 不召回 M10

    def test_expired_qual_excluded_by_filter(self):
        dsl = retrieval.build_dsl({"category": "紧固件/螺栓", "spec": "M8",
                                   "quantity": 5000, "deadline_days": 14,
                                   "qualifications": ["ISO9001"]}, "2026-12-31", self.cfg)
        hard = dsl["_meta"]["hard_filters"]
        self.assertTrue(any("qual_valid_to" in f.get("range", {}) for f in hard))
        self.assertTrue(any(f.get("term") == {"qual_expired": False} for f in hard))
        hits = retrieval.InMemorySearcher(self.repo.fetch_documents()).search(dsl)
        expired = {"5", "11", "19"}
        self.assertFalse(expired & {h["supplier_id"] for h in hits})  # filter 阶段即排除

    def test_relax_keeps_hard_and_demand(self):
        fields = {"category": "紧固件/螺栓", "spec": "M8", "quantity": 5000,
                  "deadline_days": 14, "qualifications": ["ISO9001"]}
        d0 = retrieval.build_dsl(fields, "2026-12-31", self.cfg, 0)
        d1 = retrieval.build_dsl(fields, "2026-12-31", self.cfg, 1)
        self.assertEqual(d0["_meta"]["hard_filters"], d1["_meta"]["hard_filters"])
        self.assertTrue(d1["_meta"]["demand_unchanged"])
        # 账期只做排序因子，不进 filter
        self.assertFalse(any("max_payment_days" in str(f) for f in
                             d0["query"]["function_score"]["query"]["bool"]["filter"]))

    def test_top20_is_suppliers(self):
        fields = {"category": "紧固件/螺栓", "spec": "M8", "quantity": 5000,
                  "deadline_days": 14, "qualifications": ["ISO9001"]}
        r = retrieval.search_suppliers(fields, "2026-12-31", self.repo, self.cfg)
        self.assertEqual(r["recall_count"], 20)          # 20 家供应商，不是 20 个 SKU
        self.assertEqual(len(r["candidates"]), 20)
        self.assertTrue(all("supplier_id" in c and "skus" in c for c in r["candidates"]))
        self.assertTrue(all("qual_snapshot" in c and "max_payment_days" in c and "confidence" in c
                            for c in r["candidates"]))   # 可供物料/资质快照/账期/匹配置信度


class TestGateway(unittest.TestCase):
    def test_forbidden_not_downgraded(self):
        gw, repo = fresh_gateway()
        # 品类级行权限越权：角色不在允许列表 → 403 并记审计，不降级放行
        ctx = {"user_id": "svc", "roles": ["outsider"], "trace_id": "tr", "session_id": "ss"}
        r = gw.call("search_suppliers", {"category": "紧固件/螺栓", "quantity": 5000,
                                         "deadline_days": 14}, ctx=ctx)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"]["code"], "403_FORBIDDEN")
        self.assertTrue(any(a["return_code"] == "403_FORBIDDEN" for a in repo.audit_log))
        self.assertFalse(r["error"]["retryable"])

    def test_identity_not_from_model(self):
        gw, _ = fresh_gateway()
        r = gw.call("search_suppliers", {"category": "紧固件/螺栓", "quantity": 5000,
                                         "deadline_days": 14, "user_id": "admin"},
                   ctx={"user_id": "svc", "roles": ["admin_role"], "trace_id": "t", "session_id": "s"})
        self.assertEqual(r["error"]["code"], "IDENTITY_FORBIDDEN")

    def test_direct_call_vs_gateway(self):
        self.assertTrue(gateway.must_pass_gateway("price_library"))
        self.assertFalse(gateway.must_pass_gateway("归一化公式"))
        self.assertTrue(gateway.is_direct_call("归一化公式"))
        self.assertTrue(gateway.is_direct_call("条件边布尔判定"))
        self.assertFalse(gateway.is_direct_call("search_suppliers"))

    def test_missing_baseline(self):
        gw, _ = fresh_gateway()
        ctx = gw.inject_identity(None)
        r = gw.call("price_library", {"sku_id": "S-NOHIST", "window_months": 12}, ctx=ctx)
        self.assertEqual(r["data"]["baseline"], "缺基准")     # 不猜均价


class TestIdempotency(unittest.TestCase):
    def test_repeat_and_out_of_order(self):
        repo = InMemoryRepository(build_demo_fixtures())
        self.assertEqual(make_idem_key(7, "INQ-1"), "7:INQ-1")
        a = receive_quote_with_idempotency(repo, 7, "INQ-1", {"p": 8.0})
        b = receive_quote_with_idempotency(repo, 7, "INQ-1", {"p": 8.2})
        self.assertEqual(a["version"], 1)
        self.assertEqual(b["version"], 2)        # 重复回价覆盖同一条且 version+1
        receive_quote_with_idempotency(repo, 3, "INQ-1", {"p": 7.9})   # 乱序
        rows = repo.get_quote_responses("INQ-1")
        self.assertEqual(sorted(r["supplier_id"] for r in rows), ["3", "7"])  # 按 ID 归位
        c = check_completeness(repo, "INQ-1", ["3", "7", "9"])
        self.assertEqual(c["status"], "partial")
        self.assertIn("未齐", c["mark"])

    def test_resume_semantics_separated(self):
        s = resume_semantics()
        self.assertIn("interrupt", s)
        self.assertIn("thread_id_checkpoint", s)
        self.assertIn("恢复的是状态", s["key_rule"])


class TestObservability(unittest.TestCase):
    def test_node_and_edge_logs_recorded(self):
        from app import observability
        app = sg.build_app()
        app.invoke({"raw_query": "M8 不锈钢螺栓 5000 个，两周内到货", "fields": {},
                    "candidates": [], "quotes": [], "anomaly_flags": [], "retry_count": 0,
                    "stage": "init", "thread_id": "t-obs", "recall_count": 0,
                    "missing_fields": []}, {"configurable": {"thread_id": "t-obs"}})
        s = observability.node_log_summary()
        self.assertGreater(s["nodes_recorded"], 0)
        self.assertGreater(s["edges_recorded"], 0)
        self.assertIn("cost_ms", s["node_logs"][0])
        self.assertIn("decision", s["edge_logs"][0])


if __name__ == "__main__":
    unittest.main()
