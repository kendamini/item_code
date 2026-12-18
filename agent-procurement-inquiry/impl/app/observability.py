"""步骤 12.4（手册 12.4 / 5.5）：把复盘那条补上——一开始就记录每个节点的耗时和失败原因。

【A】每节点记录：耗时、输入输出大小、Token 消耗、失败原因、异常类型；
【A】每条件边判定记录：State 快照 + 判定结果（可回放定位，不用重跑 LLM）；
【A】网关留痕一行结构见 8.4；审计日志覆盖 prompt/trace 且写入前脱敏。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

NODE_LOGS: list[dict] = []
EDGE_LOGS: list[dict] = []


def log_node(node: str, cost_ms: float, in_size: int, out_size: int,
             tokens: int = 0, error_type: str | None = None, failure_reason: str | None = None):
    NODE_LOGS.append({"ts": datetime.now(timezone.utc).isoformat(), "node": node,
                      "cost_ms": round(cost_ms, 3), "in_size": in_size, "out_size": out_size,
                      "tokens": tokens, "error_type": error_type, "failure_reason": failure_reason})


def log_edge(edge: str, state_snapshot: dict, decision: str):
    EDGE_LOGS.append({"ts": datetime.now(timezone.utc).isoformat(), "edge": edge,
                      "state_snapshot": _safe(state_snapshot), "decision": decision})


def _safe(obj):
    """快照序列化：副作用对象（ES client / DB 连接）绝不能进 State，也不能进日志。"""
    try:
        return json.loads(json.dumps(obj, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {"_repr": repr(obj)[:500]}


def node_log_summary() -> dict:
    return {"node_logs": NODE_LOGS, "edge_logs": EDGE_LOGS,
            "nodes_recorded": len(NODE_LOGS), "edges_recorded": len(EDGE_LOGS)}
