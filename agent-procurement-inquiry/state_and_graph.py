"""智能采购询价 Agent 系统 · State / 条件边 / 图骨架
对应主文档 5.2 / 5.3 / 5.4 / 6.1。

口径分级：
  【A】State 8 字段最小集、四类分支判定、回退上限 2 次、PostgresSaver、interrupt —— 材料确认
  【C】TypedDict 具体实现、节点编号 M0-M7、代码骨架 —— 复刻设计，面试不要当实测讲
面试讲 State 时只讲 8 字段最小集；recall_count / missing_fields 在手册里是条件边判定字段。
"""

from typing import TypedDict, Annotated
import operator

# ---------------- 配置（【A】口径，写在配置里而非硬编码在图里） ----------------
MAX_RETRY = 2          # 【A】回退上限 2 次
MIN_RECALL = 8         # 【A】召回 < 8 家触发放宽（业务兜底值，非扫描结论）
TOP_K = 20             # 【A】Top20 供应商粒度
ANOMALY_THRESHOLD = 0.30  # 【A】偏离历史均价 30% 标红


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


# ---------------- 节点占位（实现见主文档各章） ----------------
def parse_node(s):        # 第 4 章：Qwen3-8B + Pydantic，队友负责
    ...
def clarify_node(s):      # M1 澄清，模板/规则，不调模型
    ...
def retrieve_node(s):     # 第 7 章：ES bool DSL，本人负责
    ...
def relax_node(s):        # M3 放宽地域/品类，每次只改一个变量
    ...
def compare_node(s):      # 第 9 章：归一化纯函数 + 异常检测，队友负责
    ...
def review_node(s):       # M5 interrupt 等人审
    ...
def report_node(s):       # 第 10 章：结构化询价单 + 可核对依据
    ...
def fallback_node(s):     # M7 降级留痕，不能静默
    ...
def human_input_node(s):  # 回退用尽转人工录入
    ...


# ---------------- 图骨架 ----------------
def build_app(pg_dsn: str):
    from langgraph.graph import StateGraph, END
    from langgraph.checkpoint.postgres import PostgresSaver

    g = StateGraph(InquiryState)
    for name, fn in {
        "parse": parse_node, "clarify": clarify_node, "retrieve": retrieve_node,
        "relax": relax_node, "compare": compare_node, "human_review": review_node,
        "report": report_node, "fallback": fallback_node, "human_input": human_input_node,
    }.items():
        g.add_node(name, fn)

    g.set_entry_point("parse")
    g.add_conditional_edges("parse", route_after_parse)
    g.add_edge("clarify", "parse")
    g.add_conditional_edges("retrieve", route_after_retrieve)
    g.add_edge("relax", "retrieve")
    g.add_conditional_edges("compare", route_after_compare)
    g.add_edge("human_review", "report")
    g.add_edge("report", END)
    g.add_edge("fallback", END)
    g.add_edge("human_input", END)

    with PostgresSaver.from_conn_string(pg_dsn) as saver:
        saver.setup()
        # interrupt 是图内挂起；thread_id 重载 checkpoint 是跨进程恢复，两套机制分开
        return g.compile(checkpointer=saver, interrupt_before=["human_review"])


# 调用：app.invoke(state, config={"configurable": {"thread_id": thread_id}})
# 人审续跑：app.invoke(Command(resume=decision), config=同上)
# 注意：副作用对象（ES client、DB 连接）绝不能进 State，否则 checkpointer 序列化直接失败。
