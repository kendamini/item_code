"""步骤 10（手册 13.1⑩ / 第 10 章）：报告与单据渲染。

【A】信任靠三件事，不靠模型说得自信：
  ① 可解释：对比表里每一项归一化的计算过程可见（含税多少、运费摊了多少、账期折现多少）；
  ② 可溯源：每个供应商报价能点回原始报价记录和时间戳，报告是某个时间点的**快照**；
  ③ 有兜底：异常报价不自己下结论，标红转人工复核，复核率是公开指标（15%）。
【A】推荐理由展示：归一化明细、历史价对比、标红原因、报价时间戳——**给依据不给结论**；
  采购员坚持选 B：不硬拦，但填理由；标红项要二次确认；系统记录理由形成闭环。
【A】报告节点业务代码为主、Prompt 为辅（compare 主体是确定性数值计算），
  然后才调一次模型把对比表翻译成一句人类可读的推荐理由；确定性的事交给代码，不确定性的事交给模型。
"""
from __future__ import annotations

from datetime import datetime, timezone

from .db import args_hash


def render_comparison_table(compare_table: list[dict], timestamp: str | None = None) -> list[dict]:
    """【A】归一化明细 + 历史价对比 + 标红原因 + 报价时间戳，不是只给一个总分。"""
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    out = []
    for r in compare_table:
        d = r.get("detail", {})
        out.append({
            "supplier_id": r.get("supplier_id"),
            "含税换算": d.get("含税换算"),
            "运费": d.get("运费"),
            "账期折现天数": d.get("账期折现天数"),
            "资金成本率 r": d.get("资金成本率 r"),
            "到厂总成本": r.get("total_incl_tax"),
            "折现后综合成本": r.get("present_value"),
            "历史均价": r.get("historical_avg_price"),
            "偏离": r.get("deviation"),
            "标红原因": r.get("anomaly_basis") if r.get("anomaly") in ("偏高", "偏低") else None,
            "基准状态": r.get("anomaly") if r.get("anomaly") == "缺基准" else "正常",
            "近3次成交价": r.get("recent_3_deals"),
            "报价时间戳": ts,
            "可溯源": f"quote_id/tier={r.get('tier')}（原始报价记录按 ID 引用）",
        })
    return out


def _recommend_reason(compare_table: list[dict]) -> str:
    """【A】业务代码为主、Prompt 为辅：这里用模板拼接（直连不过网关）产出一句可读理由；
    私有化模型 adapter 可在部署侧替换本函数，但数值不由模型生成。"""
    if not compare_table:
        return "无可用报价，转人工。"
    best = compare_table[0]
    return (f"按含税→运费摊薄→账期折现归一化后，供应商 {best['supplier_id']} "
            f"综合成本 {best.get('present_value')} 最低；以上为可核对依据，不是结论，请采购员拍板。")


def render_inquiry_doc(args: dict, repo, cfg=None) -> dict:
    """【A】结构化询价单（供采购员确认/发出）；发询价属不可补偿动作，放最后一步。"""
    ts = datetime.now(timezone.utc).isoformat()
    # 大对象只传引用：compare_table_ref / anomaly_flags_ref 由外部存储按 ID 引用
    return {
        "inquiry_id": args["inquiry_id"],
        "compare_table_ref": args["compare_table_ref"],
        "anomaly_flags_ref": args.get("anomaly_flags_ref"),
        "snapshot_at": ts,
        "snapshot_note": "询价单是某个时间点的报价快照，不是长期承诺价；可溯源到原始报价记录与时间戳",
        "basis": ["归一化明细可解释", "历史价对比", "标红原因", "报价时间戳"],
        "recommend_reason": _recommend_reason([]),   # 由 compare 对比表注入时替换（给依据不给结论）
        "human_decision_required": True,
    }


def record_human_decision(repo, inquiry_id, decision: str, reason: str = "") -> dict:
    """【A】采购员改选：不硬拦但填理由；标红项二次确认；系统记录理由形成闭环。"""
    row = repo.append_action_ledger(
        thread_id=str(inquiry_id), action=f"human_decision:{decision}",
        idem_key=f"decision:{inquiry_id}:{decision}",
        hash_=args_hash("human_decision", {"decision": decision, "reason": reason}))
    return {"decision": decision, "reason": reason, "closed_loop": True, "ledger": row}
