"""【C】离线验收执行器：无 langgraph 依赖时复现 StateGraph / 条件边纯函数 /
checkpointer super-step / interrupt_before / thread_id 重载的**同一套语义**。

生产路径始终是 impl/state_and_graph.py::build_app 的真 LangGraph StateGraph + PostgresSaver；
本模块只在 MOCK_MODE=1 且未安装 langgraph 时启用，让 13.2 验收可在纯标准库下实跑。
这不是新架构，只是状态图语义的可运行降级实现，不引入规格外术语。

【A】节点之间串行（有数据依赖），并发只在单个工具内部；
【A】变长累积字段配 reducer，普通字段覆盖写；两节点写同一 key 且没 reducer 抛 InvalidUpdateError；
【A】恢复的是状态不是副作用：从下个 super-step 继续，不重跑已完成节点。
"""
from __future__ import annotations

import copy
import operator
import time

from . import observability

END = "__end__"
# 与 impl/state_and_graph.py 的 InquiryState 注解保持一致
REDUCERS = {"quotes": operator.add, "retry_count": operator.add}


class InvalidUpdateError(RuntimeError):
    """两个并发节点写同一 key 且没 reducer（手册 5.2 硬约束）。"""


class Command:
    """图内人审续跑：Command(resume=人工决定)。"""

    def __init__(self, resume=None):
        self.resume = resume


def assert_no_invalid_update(updates: list[tuple[str, dict]]):
    seen: dict[str, str] = {}
    for node, upd in updates:
        for k in upd:
            if k in REDUCERS:
                continue
            if k in seen:
                raise InvalidUpdateError(f"两个节点写同一 key '{k}' 且没 reducer: {seen[k]} / {node}")
            seen[k] = node


def apply_update(state: dict, update: dict) -> dict:
    out = dict(state)
    for k, v in (update or {}).items():
        if k in REDUCERS and k in out and out[k] is not None:
            out[k] = REDUCERS[k](out[k], v)
        else:
            out[k] = v
    return out


class InMemoryCheckpointer:
    """checkpoint 按 thread_id + checkpoint_ns 落整份 State 快照（生产用 PostgresSaver）。"""

    def __init__(self):
        self.records: dict[tuple[str, str], list[dict]] = {}

    def setup(self):
        return self

    def put(self, thread_id: str, ns: str, step: int, state: dict, next_node: str):
        self.records.setdefault((thread_id, ns), []).append(
            {"step": step, "state": copy.deepcopy(state), "next": next_node,
             "checkpoint_ns": ns})

    def latest(self, thread_id: str, ns: str = ""):
        recs = self.records.get((thread_id, ns))
        return recs[-1] if recs else None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class StateGraph:
    """与 langgraph.graph.StateGraph 同名的离线替身（相同 add_node / 条件边 / 编译 API）。"""

    def __init__(self, state_schema):
        self.state_schema = state_schema
        self.nodes: dict[str, object] = {}
        self.conditional: dict[str, object] = {}
        self.edges: dict[str, str] = {}
        self.entry_point: str | None = None

    def add_node(self, name: str, fn):
        self.nodes[name] = fn

    def set_entry_point(self, name: str):
        self.entry_point = name

    def add_conditional_edges(self, src: str, router):
        self.conditional[src] = router

    def add_edge(self, src: str, dst: str):
        self.edges[src] = dst

    def compile(self, checkpointer=None, interrupt_before=None):
        return CompiledOfflineGraph(self, checkpointer or InMemoryCheckpointer(),
                                   list(interrupt_before or []))


class CompiledOfflineGraph:
    def __init__(self, graph: StateGraph, checkpointer, interrupt_before: list[str]):
        self.graph = graph
        self.checkpointer = checkpointer
        self.interrupt_before = interrupt_before
        # 与真 LangGraph 一致：checkpointer 需要 setup() 建 checkpoint 表
        self.checkpointer.setup()

    def get_state(self, config: dict):
        tid = config["configurable"]["thread_id"]
        return self.checkpointer.latest(tid) or {"step": 0, "state": {}, "next": self.graph.entry_point}

    def invoke(self, input_, config: dict):
        tid = config["configurable"]["thread_id"]
        ns = config.get("configurable", {}).get("checkpoint_ns", "")
        rec = self.checkpointer.latest(tid, ns)
        resumed, bypass_interrupt = False, False
        if isinstance(input_, Command):
            if rec is None:
                raise RuntimeError("Command(resume=...) 但没有挂起的 checkpoint")
            state = copy.deepcopy(rec["state"])
            state["human_decision"] = input_.resume
            node, step = rec["next"], rec["step"]
            resumed, bypass_interrupt = True, True
        elif rec and rec["next"] == END:
            # 已完成会话再重载：直接回快照，一个节点都不重跑、不重放副作用
            return {"state": copy.deepcopy(rec["state"]), "executed": [],
                    "steps": rec["step"], "resumed": True, "thread_id": tid,
                    "status": "done", "note": "已完成，从最新 checkpoint 读回状态而非重跑"}
        elif rec and rec["next"] not in (END, None):
            # 杀进程后同一 thread_id 重载：从下个 super-step 继续，不重跑已完成节点
            state, node, step = copy.deepcopy(rec["state"]), rec["next"], rec["step"]
            resumed = True
        else:
            state, node, step = copy.deepcopy(dict(input_)), self.graph.entry_point, 0
        return self._loop(state, node, step, tid, ns, resumed, bypass_interrupt)

    def _loop(self, state, node, step, thread_id, ns, resumed, bypass_interrupt):
        executed = []
        while node and node != END and step < 100:   # 回退上限由条件边纯函数控制
            if node in self.interrupt_before and not bypass_interrupt:
                self.checkpointer.put(thread_id, ns, step, state, node)
                return {"__interrupt__": True, "node": node, "state": copy.deepcopy(state),
                        "payload": build_interrupt_payload(state, node),
                        "thread_id": thread_id, "resumed": resumed}
            fn = self.graph.nodes.get(node)
            if fn is None:
                raise RuntimeError(f"未知节点: {node}")
            t0 = time.perf_counter()
            try:
                update = fn(state)
                err = None
            except Exception as exc:
                observability.log_node(node, (time.perf_counter() - t0) * 1000,
                                      _size(state), 0, error_type=type(exc).__name__,
                                      failure_reason=str(exc)[:300])
                raise
            cost = (time.perf_counter() - t0) * 1000
            observability.log_node(node, cost, _size(state), _size(update))
            state = apply_update(state, update)
            executed.append(node)
            step += 1
            if node in self.graph.conditional:
                router = self.graph.conditional[node]
                nxt = router(state)
                observability.log_edge(f"after_{node}", state, nxt)
            else:
                nxt = self.graph.edges.get(node, END)
            self.checkpointer.put(thread_id, ns, step, state, nxt)
            node = nxt
            bypass_interrupt = False
        return {"state": state, "executed": executed, "steps": step,
                "resumed": resumed, "thread_id": thread_id, "status": "done"}


def _size(obj) -> int:
    try:
        import json
        return len(json.dumps(obj, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return len(repr(obj))


def build_interrupt_payload(state: dict, node: str) -> dict:
    """【A】前端拿到待审 payload：操作类型、参数、影响范围、与当前值的 diff。"""
    return {"operation": node, "stage": state.get("stage"),
            "params": {"anomaly_flags": state.get("anomaly_flags", [])},
            "impact_scope": {"suppliers": len(state.get("candidates", []))},
            "diff_with_current": {"标红项": len(state.get("anomaly_flags", [])),
                                  "候选供应商": len(state.get("candidates", []))},
            "resume_hint": "Command(resume={'decision': 'approve'|'reject', 'reason': '...'})"}
