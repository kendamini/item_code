"""智能采购询价 Agent 系统 · State / 条件边 / 图骨架
对应主文档 5.2 / 5.3 / 5.4 / 6.1。

口径分级：
  【A】State 8 字段最小集、四类分支判定、回退上限 2 次、PostgresSaver、interrupt —— 材料确认
  【C】TypedDict 具体实现、节点编号 M0-M7、代码骨架 —— 复刻设计，面试不要当实测讲
面试讲 State 时只讲 8 字段最小集；recall_count / missing_fields 在手册里是条件边判定字段。
"""

from typing import TypedDict, Annotated
import operator
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from app.config import get_config as _get_config

# ---------------- 配置（【A】口径，写在 config.yaml 里而非硬编码在图里） ----------------
_CFG = _get_config()
MAX_RETRY = int(_CFG.get("max_retry", 2))          # 【A】回退上限 2 次
MIN_RECALL = int(_CFG.get("min_recall", 8))        # 【A】召回 < 8 家触发放宽（业务兜底值，非扫描结论）
TOP_K = int(_CFG.get("top_k", 20))                 # 【A】Top20 供应商粒度
ANOMALY_THRESHOLD = float(_CFG.get("anomaly_threshold", 0.30))  # 【A】偏离历史均价 30% 标红


# ---------------- State（TypedDict 最小集） ----------------
class InquiryState(TypedDict):
    raw_query: str
    fields: dict                                   # 需求解析（队友）→ Pydantic 校验
    candidates: list                               # Top20 供应商候选
    quotes: Annotated[list, operator.add]          # 累积字段配 reducer，避免 InvalidUpdateError
    anomaly_flags: list
    retry_count: Annotated[int, operator.add]
    stage: str
    thread_id: str
    # 以下两个是条件边判定字段（手册口径），复刻时提升到顶层便于纯函数判定
    recall_count: int
    missing_fields: list


# ---------------- 条件边：纯函数 + 布尔字段，不交给模型裁量 ----------------
def route_after_parse(s: InquiryState) -> str:
    """字段缺失 → 澄清；schema 校验失败 → 重试解析；上限 2 次转人工录入"""
    if s.get("missing_fields"):
        return "clarify" if s["retry_count"] < MAX_RETRY else "human_input"
    return "retrieve"


def route_after_retrieve(s: InquiryState) -> str:
    """召回 < 8 家 → 放宽地域/品类（不回退需求、不放松资质硬约束）"""
    if s["recall_count"] < MIN_RECALL:
        return "relax" if s["retry_count"] < MAX_RETRY else "human_input"
    return "compare"


def route_after_compare(s: InquiryState) -> str:
    """标红 → 人工复核（interrupt），不自动定标"""
    return "human_review" if s.get("anomaly_flags") else "report"


# 每种 State 组合一条单测用例；判定错了靠 State 快照回放定位，不用重跑 LLM
CONDITION_EDGE_CASES = [
    ({"missing_fields": ["spec"], "retry_count": 0}, "clarify"),
    ({"missing_fields": ["spec"], "retry_count": 2}, "human_input"),
    ({"recall_count": 7, "retry_count": 0}, "relax"),
    ({"recall_count": 8, "retry_count": 0}, "compare"),
    ({"recall_count": 7, "retry_count": 2}, "human_input"),
    ({"anomaly_flags": [{"supplier_id": 1, "reason": "偏离 37%"}]}, "human_review"),
    ({"anomaly_flags": []}, "report"),
]


# ---------------- 节点实现（骨架占位 → 委托 app.nodes 的可运行实现） ----------------
# 【A】9 个节点：4 主链 + 异常/兜底；节点之间串行，并发只在单个工具内部。
# 延迟 import：保证纯函数与 7 组条件边用例在无第三方依赖时也能直接跑。
def _node(name: str, s: dict):
    from app import nodes
    return getattr(nodes, f"{name}_node")(s)


def parse_node(s):        return _node("parse", s)
def clarify_node(s):      return _node("clarify", s)
def retrieve_node(s):     return _node("retrieve", s)
def relax_node(s):        return _node("relax", s)
def compare_node(s):      return _node("compare", s)
def review_node(s):       return _node("review", s)
def report_node(s):       return _node("report", s)
def fallback_node(s):     return _node("fallback", s)
def human_input_node(s):  return _node("human_input", s)


NODE_FUNCS = {
    "parse": parse_node, "clarify": clarify_node, "retrieve": retrieve_node,
    "relax": relax_node, "compare": compare_node, "human_review": review_node,
    "report": report_node, "fallback": fallback_node, "human_input": human_input_node,
}


# ---------------- 图骨架（骨架 5.4，机制为【A】） ----------------
def build_graph(StateGraph, END):
    g = StateGraph(InquiryState)
    for name, fn in NODE_FUNCS.items():
        g.add_node(name, fn)
    g.set_entry_point("parse")
    g.add_conditional_edges("parse", route_after_parse)         # 纯函数，不交给模型裁量
    g.add_edge("clarify", "parse")
    g.add_conditional_edges("retrieve", route_after_retrieve)
    g.add_edge("relax", "retrieve")
    g.add_conditional_edges("compare", route_after_compare)
    g.add_edge("human_review", "report")
    g.add_edge("report", END)
    g.add_edge("fallback", END)
    g.add_edge("human_input", END)
    return g


def build_app(pg_dsn: str | None = None, use_offline: bool | None = None):
    """编译图。

    生产：真 LangGraph StateGraph + PostgresSaver（checkpoint 落 PostgreSQL，按 thread_id 检索与审计）；
    MOCK_MODE=1：真 LangGraph + InMemorySaver；未安装 langgraph 时用同语义离线执行器跑验收。
    【A】interrupt 是图内挂起，thread_id 重载 checkpoint 是跨进程恢复，两套机制严格分开。
    """
    from app import config
    offline = config.is_mock_mode() if use_offline is None else use_offline
    if not offline:
        try:
            from langgraph.graph import StateGraph, END
            from langgraph.checkpoint.postgres import PostgresSaver
        except ImportError as exc:
            raise RuntimeError("生产模式需要 langgraph 与 langgraph-checkpoint-postgres") from exc
        # 新版 langgraph-checkpoint-postgres 的 from_conn_string 是 @contextmanager，
        # 返回 Generator[PostgresSaver] 而非 Saver；手动 __enter__ 并保活上下文，
        # 否则 with 退出会关闭连接、checkpointer 无法伴随 app 全生命周期。
        global _SAVER_CONTEXT
        _SAVER_CONTEXT = PostgresSaver.from_conn_string(pg_dsn or config.get_config()["pg_dsn"])
        saver = _SAVER_CONTEXT.__enter__()
        saver.setup()
        return build_graph(StateGraph, END).compile(
            checkpointer=saver, interrupt_before=["human_review"])
    # MOCK_MODE=1 恒定走同语义离线执行器：28 条验收不因本机是否装了 langgraph 而改变语义
    # （interrupt 标记与节点日志钩子由 offline_graph 提供；真 LangGraph 只在 MOCK_MODE=0 启用）
    from app.offline_graph import StateGraph, END, InMemoryCheckpointer
    return build_graph(StateGraph, END).compile(
        checkpointer=InMemoryCheckpointer(), interrupt_before=["human_review"])


# 调用：app.invoke(state, config={"configurable": {"thread_id": thread_id}})
# 人审续跑：app.invoke(Command(resume=decision), config=同上)
# 注意：副作用对象（ES client、DB 连接）绝不能进 State，否则 checkpointer 序列化直接失败。
