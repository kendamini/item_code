"""步骤 6（手册 13.1⑥ / 6.1 / 6.2 / 6.3）：恢复与幂等。

【A】两套「停下来」严格区分：
  - `interrupt` 图内确认：流程还在跑，走到人工确认节点挂起，等人确认后从挂起点继续；
  - `thread_id` 重载 checkpoint：询价发出后跨小时等回价，进程可能已重启，
    PostgresSaver 持久化的 State 快照按 thread_id 读回来接着跑（跨进程、跨小时的完整会话）。

【A】幂等键 = `供应商ID + 询价单号`，业务语义生成，绝不由模型生成、绝不随机 UUID、
    绝不按调用次数生成。重复回价覆盖同一条并记 version+1；乱序按 ID 归位不按到达顺序拼。
【A】**恢复的是状态，不是副作用**：恢复点之后的副作用不会自动回滚，必须配动作台账，
    写操作带幂等键，否则重复下单、重复发消息。
【A】用「报价截止时间 + 已回/未回清单」判断齐套，超时按已回部分进比价并标「未齐」。
【A】下游超时但实际成功：先查状态再决定，「超时」只能判未知，不能直接判失败。
"""
from __future__ import annotations

from datetime import datetime, timezone

from .db import args_hash


def make_idem_key(supplier_id, inquiry_id) -> str:
    """业务语义键：供应商ID + 询价单号。禁止 UUID / 调用次数 / 模型生成。"""
    return f"{supplier_id}:{inquiry_id}"


def receive_quote_with_idempotency(repo, supplier_id, inquiry_id, payload: dict) -> dict:
    """【A】去重表 TTL 过期靠业务唯一约束兜底（quote_response 主键 = 供应商ID+询价单号）。"""
    key = make_idem_key(supplier_id, inquiry_id)
    # 【A】下游超时但实际成功：先查状态再决定，「超时」只能判未知，不能直接判失败。
    # 完全相同的重复投递（同一 payload）→ 幂等直接回首次结果；
    # 供应商改价（payload 不同）→ 覆盖同一条并 version+1，乱序按 ID 归位。
    existing = next((r for r in repo.get_quote_responses(inquiry_id)
                     if str(r["supplier_id"]) == str(supplier_id)), None)
    if existing and existing.get("payload") == payload:
        return {"status": "duplicate", "version": existing.get("version"),
                "result_ref": f"quote_response:{key}", "idem_key": key,
                "note": "直接回首次结果，不重复落副作用"}
    row = repo.get_idempotency(key)
    if row and row.get("status") == "processing" and existing is None:
        # 上次处理中断（未知状态）：靠业务唯一约束兜底，继续覆盖式写入
        pass
    repo.set_idempotency(key, "processing")
    result = repo.receive_quote(supplier_id, inquiry_id, payload)
    repo.set_idempotency(key, "success", result_ref=f"quote_response:{key}")
    repo.append_action_ledger(thread_id=str(inquiry_id), action="receive_quote",
                              idem_key=key, hash_=args_hash("receive_quote", payload))
    return {"status": "ok", **result, "idem_key": key}


def validate_external_world(repo, thread_id: str, inquiry_id=None) -> dict:
    """【A】恢复：取最新 checkpoint → 先校验外部世界状态（回价是否已到、是否已发过询价单）
    → 不重跑已完成节点。"""
    sent = [a for a in getattr(repo, "action_ledger", [])
            if a.get("thread_id") == str(thread_id) and a.get("action") == "send_inquiry"]
    responses = repo.get_quote_responses(inquiry_id) if inquiry_id is not None else []
    return {"quotes_arrived": len(responses), "already_sent_inquiry": bool(sent),
            "sent_idempotency_keys": [a["idem_key"] for a in sent],
            "note": "恢复的是状态不是副作用：已发询价/已收回价不重放"}


def check_completeness(repo, inquiry_id, expected_suppliers: list, deadline_at: str | None = None) -> dict:
    """【A】报价截止时间 + 已回/未回清单判断齐套；超时按已回部分进比价并标「未齐」。"""
    responses = repo.get_quote_responses(inquiry_id)
    returned = {str(r["supplier_id"]) for r in responses}
    expected = {str(s) for s in expected_suppliers}
    missing = sorted(expected - returned)
    timed_out = False
    if deadline_at:
        try:
            timed_out = datetime.now(timezone.utc) > datetime.fromisoformat(deadline_at.replace("Z", "+00:00"))
        except ValueError:
            timed_out = False
    complete = not missing and not timed_out
    return {"complete": complete, "status": "closed" if complete else "partial",
            "returned": sorted(returned), "missing": missing,
            "timed_out": timed_out,
            "mark": None if complete else "未齐（超时按已回部分进比价）"}


def resume_semantics() -> dict:
    """【A】两套恢复不能混，供文档/接口自述使用。"""
    return {
        "interrupt": {"场景": "流程还在跑，走到人工确认节点挂起",
                       "机制": "图内 interrupt，Command(resume=...) 从挂起点继续",
                       "恢复对象": "当前进程内的图执行"},
        "thread_id_checkpoint": {"场景": "询价发出后跨小时等回价，进程可能已重启",
                                 "机制": "PostgresSaver 持久化 State 快照，按 thread_id 读回来接着跑",
                                 "恢复对象": "跨进程、跨小时的完整会话"},
        "key_rule": "恢复的是状态，不是副作用；写操作带幂等键 + 动作台账",
    }
