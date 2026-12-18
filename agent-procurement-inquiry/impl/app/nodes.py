"""步骤 5（手册 13.1⑤ / 2.3 / 5.5 / 12.4）：9 个节点的业务实现。

【A】主链路四个业务节点 = parse → retrieve → compare → report；
额外节点 = clarify（澄清）、relax（放宽检索）、human_review（人工复核）、
fallback（兜底）、human_input（回退用尽转人工录入）。
【A】节点之间串行（有数据依赖），并发只在单个工具内部；节点之间传的是 State 里的
结构化字段，不传自由文本，所以下游不会被模型改写。
【A】模型只在需求解析和报告生成两端用；中间是确定性计算。
【A】副作用对象（ES client、DB 连接、网关）绝不进 State，否则 checkpointer 序列化失败。

【职责边界】需求解析（Qwen3-8B / 91%）与比价归一化规则是队友和采购顾问做的，
本人只接结构化输出与归一化函数；本文件不宣称设计这两块。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import normalize as normalize_core   # impl/normalize.py（骨架复制扩展，归一化纯函数直连不过网关）

from . import config, gateway, report, retrieval, tools
from .db import args_hash, get_repository
from .fields import SchemaError, delivery_date, parse_requirement
from .recovery import check_completeness, validate_external_world
from .report import record_human_decision

_GW = None


def _gateway():
    """网关/DB client 放模块级，不进 State（副作用对象不进 State）。"""
    global _GW
    if _GW is None:
        repo = get_repository()
        gw = gateway.ToolGateway(repo)
        tools.register_tools(gw, repo)
        _GW = gw
    return _GW


def _call(tool: str, args: dict, state: dict, ctx_overrides: dict | None = None):
    """走网关调用；结构化错误不抛给 LLM；可重试错误退避重试 2 次，仍失败转降级/人工。"""
    gw = _gateway()
    ctx = gw.inject_identity(state.get("user_token"))
    if ctx_overrides:
        ctx.update(ctx_overrides)          # 编排层内部变量（服务端注入），不由模型裁量
    for attempt in range(3):               # 检索超时退避重试 2 次
        out = gw.call(tool, args, ctx=ctx)
        if out["ok"]:
            return out["data"]
        err = out["error"]
        if not err["retryable"]:           # 永久错误和越权不重试
            return None
        time.sleep(0.01 * (attempt + 1))
    return None


def _r(cfg):
    """【B】capital_rate_r 未确认时用材料 9.2 算例隐含常量做机制演示，明确标注非实测口径。"""
    r = config.capital_rate()
    return (r, "config") if r is not None else (normalize_core.CAPITAL_RATE_R, "9.2 算例复现常量（非实测/非业务配置）")


# ---------------- M0 parse：需求解析（队友模块，本人接住结构化输出） ----------------
def parse_node(s: dict) -> dict:
    if s.get("stage") == "clarified":
        # 澄清已补齐，直接用 State 里的 fields，不重跑模型
        return {"missing_fields": [], "stage": "parsed"}
    try:
        p = parse_requirement(s["raw_query"])
    except SchemaError as exc:
        # schema 校验失败 → 编排层重试解析 ≤2 次，不让模型自己决定要不要再试
        return {"retry_count": 1, "stage": "parse_schema_failed", "last_error": str(exc)}
    d = p["fields"]
    return {"fields": d, "missing_fields": list(d.get("missing_fields") or []),
            "stage": "parsed", "delivery_date": p["delivery_date"],
            "confidence": p["confidence"]}


# ---------------- M1 clarify：模板/规则澄清，不调模型 ----------------
def _default_answers(missing: list[str], s: dict) -> dict:
    """【C】离线验收用：模拟采购员补答；真实场景由 interrupt/前端回填。"""
    base = {"category": "紧固件/螺栓", "spec": "M8", "quantity": 5000, "deadline_days": 14}
    return {k: base[k] for k in missing if k in base}


def clarify_node(s: dict) -> dict:
    fields = dict(s.get("fields") or {})
    missing = list(s.get("missing_fields") or [])
    if "clarify_answers" in s and s["clarify_answers"] == {}:
        # 采购员未补答：保留 missing_fields，retry_count 累加，交给条件边判上限
        return {"retry_count": 1, "stage": "clarify_pending"}
    answers = s.get("clarify_answers") or _default_answers(missing, s)
    for k, v in answers.items():
        if k in missing:
            fields[k] = v
    fields["missing_fields"] = []
    return {"fields": fields, "missing_fields": [], "retry_count": 1, "stage": "clarified"}


# ---------------- M2 retrieve：ES 检索（过网关） ----------------
def _search_args(s: dict) -> dict:
    f = s["fields"]
    return {"category": f["category"], "spec": f.get("spec") or "",
            "quantity": f["quantity"], "deadline_days": f["deadline_days"],
            "qualifications": f.get("qualifications") or [],
            "region": (f.get("region") or "华东"), "max_payment_days": 60}


def retrieve_node(s: dict) -> dict:
    out = _call("search_suppliers", _search_args(s), s)
    if out is None:
        # 【A】ES 整体不可用是硬依赖，无向量库兜底，走 fallback 提示稍后重试
        return {"candidates": [], "recall_count": 0, "stage": "retrieve_failed",
                "fallback_reason": "ES 检索不可用，转 fallback（不静默降级）"}
    return {"candidates": out["candidates"], "recall_count": out["recall_count"],
            "stage": "retrieved", "granularity": out["granularity"]}


# ---------------- M3 relax：只放宽地域/品类，不回退需求、不放松硬约束 ----------------
def relax_node(s: dict) -> dict:
    step = int(s.get("relax_step", 0)) + 1
    out = _call("search_suppliers", _search_args(s), s, ctx_overrides={"relax_step": step})
    if out is None:
        return {"retry_count": 1, "stage": "relax_failed"}
    return {"candidates": out["candidates"], "recall_count": out["recall_count"],
            "retry_count": 1, "relax_step": step, "stage": "relaxed",
            "demand_unchanged": True, "hard_constraints_relaxed": False}


# ---------------- M4 compare：归一化纯函数（直连）+ 异常检测（price_library 过网关） ----------------
def compare_node(s: dict) -> dict:
    cfg = config.get_config()
    cands = s.get("candidates") or []
    quantity = int(s["fields"]["quantity"])
    lead_limit = int(s["fields"]["deadline_days"])
    quote_rows = []
    for c in cands:
        quote_rows.extend(c.get("quote_rows", []))
    if not quote_rows:
        # 【A】报价全为空：边界用例，不产出错误单据，标记转人工比价
        return {"anomaly_flags": [], "compare_table": [], "stage": "compare_empty",
                "fallback_reason": "报价全为空，转人工比价"}
    # 异常检测基准：price_library 走网关（品类级行权限 + 留痕）
    baselines = {}
    degraded = False
    for sku_id in sorted({str(q["sku_id"]) for q in quote_rows}):
        b = _call("price_library", {"sku_id": sku_id,
                                    "window_months": int(cfg.get("price_window_months", 12))}, s)
        if b is None:
            degraded = True
            baselines[sku_id] = {"baseline": "缺基准", "missing_reason": "历史报价工具不可用"}
        else:
            baselines[sku_id] = b
    r, r_source = _r(cfg)
    # 【A】归一化公式与模板拼接直连不过网关；数值由代码算，模型只解释不参与算术
    res = normalize_core.rank_and_flag(
        quote_rows, quantity, r, lead_limit,
        baselines=baselines, threshold=float(cfg.get("anomaly_threshold", 0.30)),
        discount_mode=cfg.get("discount_mode", "compound"))
    meta = {"r": r, "r_source": r_source, "discount_mode": cfg.get("discount_mode", "compound"),
            "sorted_after_filter": True, "anomaly_detection": "涨和跌都标；缺基准标「缺基准」不猜均价",
            "标红落点": "anomaly_flags 非空 → 条件边进 human_review，全部转人工、不自动定标"}
    if degraded:
        meta["报告注明"] = "未包含历史价格参考（部分失败降级留痕，不静默）"
    return {"anomaly_flags": res["anomaly_flags"], "compare_table": res["compare_table"],
            "ranked": res["ranked"], "stage": "compared", "compare_meta": meta}


# ---------------- M5 human_review：interrupt 挂起点（由编译层拦截），节点读人工决定 ----------------
def review_node(s: dict) -> dict:
    d = s.get("human_decision") or {"decision": "approve", "reason": ""}
    inquiry_id = s.get("inquiry_id") or s["thread_id"]
    repo = get_repository()
    record_human_decision(repo, inquiry_id, d.get("decision", "approve"), d.get("reason", ""))
    return {"stage": "reviewed", "human_decision": d}


# ---------------- M6 report：结构化询价单 + 可核对依据（render_inquiry 过网关） ----------------
def report_node(s: dict) -> dict:
    repo = get_repository()
    cfg = config.get_config()
    inquiry_id = s.get("inquiry_id") or f"INQ-{s['thread_id']}"
    # 【A】恢复的是状态不是副作用：先校验外部世界状态，不重复发询价
    ext = validate_external_world(repo, s["thread_id"], inquiry_id)
    if ext["already_sent_inquiry"]:
        return {"stage": "reported", "note": "已发过询价单，不重放副作用", "external": ext}
    doc = _call("render_inquiry", {
        "inquiry_id": inquiry_id,
        "compare_table_ref": f"compare_table:{inquiry_id}",
        "anomaly_flags_ref": f"anomaly_flags:{inquiry_id}"}, s)
    # 【A】发询价属不可补偿动作放最后一步，带幂等键 + 动作台账
    key = f"send_inquiry:{inquiry_id}"
    repo.append_action_ledger(thread_id=s["thread_id"], action="send_inquiry",
                              idem_key=key, hash_=args_hash("send_inquiry", {"inquiry_id": inquiry_id}))
    comp = check_completeness(repo, inquiry_id,
                              [c["supplier_id"] for c in (s.get("candidates") or [])],
                              deadline_at=s.get("deadline_at"))
    table = report.render_comparison_table(s.get("compare_table") or [])
    return {"stage": "reported", "inquiry_id": inquiry_id, "inquiry_doc": doc,
            "comparison_table_rendered": table, "completeness": comp, "external": ext}


# ---------------- M7 fallback：降级留痕，不能静默 ----------------
def fallback_node(s: dict) -> dict:
    return {"stage": "fallback", "degraded": True, "fallback_reason": s.get("fallback_reason") or "工具失败转人工",
            "报告注明": "未包含历史价格参考 / 未静默降级"}


# ---------------- 回退用尽转人工录入 ----------------
def human_input_node(s: dict) -> dict:
    return {"stage": "human_input", "转人工": True,
            "reason": "回退上限 2 次用尽，转人工录入（条件边纯函数判定）"}
