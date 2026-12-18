"""步骤 7（手册 8.3 / 8.4）：4 类原子 MCP tools 的 handler（注册到网关后调用）。

【A】检索、价格库、资质主数据、单据渲染 → 4 类原子工具，符合「单一职责、参数 ≤6 个、查改拆开」；
工具选择由**节点位置决定**，不是让模型在几十个工具里挑。
【A】工具内部不接受自由 SQL，只接受结构化参数（sku_id、supplier_id）；历史报价工具用只读账号。
【A】哪些调用必须过网关是固化的，模型无权选择绕过——价格越权不可逆。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import config, retrieval
from .db import args_hash
from .gateway import GatewayError, structured_error


def register_tools(gateway, repo, cfg=None):
    """按 mcp_tools.json 的 4 个 name 注册；网关负责身份/权限/校验/留痕。"""
    cfg = cfg or config.get_config()

    # ---- ① search_suppliers（ES 检索）----
    def search_suppliers(args, ctx):
        fields = {
            "category": args["category"], "spec": args.get("spec", ""),
            "quantity": args["quantity"], "deadline_days": args["deadline_days"],
            "material": args.get("material"), "qualifications": args.get("qualifications", []),
        }
        from .fields import delivery_date
        d = delivery_date(args["deadline_days"])
        # relax_step 由编排层经 ctx 服务端注入（内部变量），不由模型传；
        # 且 inputSchema 不含该参数，模型无权选择绕过网关/放宽硬约束。
        step = int(ctx.get("relax_step", 0))
        r = retrieval.search_suppliers(fields, d, repo, cfg, relax_step=step)
        # 地域/账期偏好只影响排序，不进硬约束 filter（账期是排序因子）
        return {"candidates": r["candidates"], "recall_count": r["recall_count"],
                "granularity": "20 家供应商，不是 20 个 SKU",
                "relax_step": step, "demand_unchanged": True,
                "hard_constraints_relaxed": False}

    # ---- ② price_library（PG 价格库，只读账号语义）----
    def price_library(args, ctx):
        window = int(args.get("window_months", cfg.get("price_window_months", 12)))
        base = repo.get_price_library(args["sku_id"], args.get("quantity", 0), window)
        if base is None:
            # 【A】缺基准不猜一个均价：跳过异常检测，只输出归一化排序并标注「缺基准」
            return {"sku_id": args["sku_id"], "avg_price": None, "deals": [], "baseline": "缺基准"}
        return {**base, "baseline": "ok", "caliber": "同规格近12个月按采购量加权、与归一化后同口径"}

    # ---- ③ qualification_master（资质主数据，不返回报价）----
    def qualification_master(args, ctx):
        rows = repo.get_qualifications(args["supplier_id"], args["category_path"])
        return {"supplier_id": args["supplier_id"], "qualifications": rows,
                "hard_constraint": "valid_to >= 交付日"}

    # ---- ④ render_inquiry（写操作，需人审后调用，重复调用按幂等键返回首次结果）----
    def render_inquiry(args, ctx):
        key = f"render:{args['inquiry_id']}"
        prev = repo.get_idempotency(key)
        if prev and prev.get("status") == "success":
            return {"inquiry_id": args["inquiry_id"], "result_ref": prev.get("result_ref"),
                    "duplicate": True}
        from .report import render_inquiry_doc
        doc = render_inquiry_doc(args, repo, cfg)
        repo.set_idempotency(key, "success", result_ref=f"inquiry_doc:{args['inquiry_id']}")
        repo.append_action_ledger(thread_id=str(args["inquiry_id"]), action="render_doc",
                                  idem_key=key, hash_=args_hash("render_inquiry", args))
        return {"inquiry_id": args["inquiry_id"], "doc": doc, "duplicate": False}

    for name, handler in {
        "search_suppliers": search_suppliers, "price_library": price_library,
        "qualification_master": qualification_master, "render_inquiry": render_inquiry,
    }.items():
        gateway.register(name, handler)
    return gateway
