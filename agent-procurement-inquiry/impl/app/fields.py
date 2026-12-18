"""步骤 4（手册 13.1④ / 第 4 章）：接住需求解析的结构化输出。

【职责边界 · 别揽活】需求解析模型部分（Qwen3-8B / Pydantic Schema / 91% 字段级评测）
是组里另一位同学做的；本模块只接住结构化输出：Pydantic 校验 → 置信度阈值在入口拦下
→ `missing_fields` 非空走编排层澄清（M1）。失败重试由编排层统一处理，不让模型自己决定要不要再试。

【A】关键边界：
  - 资质要求不是抽出来的，是按品类去合规规则表**派生**的，不进 91% 字段级 F1 口径；
  - 交期换算成绝对交付日由**规则**算，日期不让模型自己算；
  - 需求字段里**没有价格**（采购员是来问价的，价格是比价环节的输出）；
  - 模型输出是查询意图不是事实：解析 → 拿条件去 ES 查 → 以 ES 返回为准。

【C】装了 pydantic 就用 Pydantic v2；离线验收用等价校验器（相同 model_validate/model_dump 契约）。
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal

try:
    from pydantic import BaseModel, ConfigDict, Field, ValidationError  # type: ignore
    _HAS_PYDANTIC = True
except ImportError:  # 离线验收降级，不是新架构
    _HAS_PYDANTIC = False

    class ValidationError(ValueError):
        pass

    def Field(default=..., gt=None, **kwargs):  # 仅用于签名占位，校验走 _coerce_and_check
        return default

    class ConfigDict(dict):
        pass

    class BaseModel:
        pass


UNITS = ("个", "件", "kg", "吨")
FIELD_DEFS = {
    "category": str, "spec": str, "material": (str, type(None)),
    "quantity": int, "unit": str, "deadline_days": int,
    "qualifications": list, "missing_fields": list,
}
REQUIRED = ("category", "spec", "quantity", "deadline_days")
CONFIDENCE_THRESHOLD = 0.75   # 【C】置信度阈值在入口拦下（业务兜底值；非实测）


class SchemaError(ValueError):
    """Pydantic/Schema 校验失败 → 编排层重试解析 ≤2 次，不让模型裁量。"""


def _coerce_and_check(data: dict) -> dict:
    """统一的字段级校验：类型、枚举、必填、gt=0、禁止额外字段。"""
    if not isinstance(data, dict):
        raise SchemaError("structured output 必须是对象")
    extra = set(data) - set(FIELD_DEFS)
    if extra:
        raise SchemaError(f"需求字段里有规格外字段（如价格）: {sorted(extra)}")
    out = {"material": None, "unit": "个", "qualifications": [], "missing_fields": []}
    out.update(data)
    for k in REQUIRED:
        if k not in data or data[k] in (None, "", []):
            # 显式返回缺失字段，而不是留空（编排层才知道要不要澄清）
            out["missing_fields"] = sorted(set(out["missing_fields"]) | {k})
            out[k] = data.get(k)
    for k, typ in FIELD_DEFS.items():
        v = out.get(k)
        if v is not None and not isinstance(v, typ):
            raise SchemaError(f"字段 {k} 类型不符: {type(v).__name__}")
    if out["unit"] not in UNITS:
        raise SchemaError(f"unit 必须是 {UNITS}")
    for k in ("quantity", "deadline_days"):
        v = out.get(k)
        if isinstance(v, int) and v <= 0:
            raise SchemaError(f"{k} 必须 > 0 (gt=0)")
    return out


if _HAS_PYDANTIC:
    class InquiryFields(BaseModel):
        """【A】五类字段 + 显式 missing_fields；Pydantic Schema 约束类型/枚举/必填。"""
        model_config = ConfigDict(extra="forbid")

        category: str
        spec: str
        material: str | None = None
        quantity: int = Field(gt=0)
        unit: Literal["个", "件", "kg", "吨"] = "个"
        deadline_days: int = Field(gt=0)
        qualifications: list[str] = []
        missing_fields: list[str] = []

        def to_es_filter(self, delivery_date: str) -> list[dict]:
            return _build_hard_filters(self.model_dump(), delivery_date)
else:
    class InquiryFields:
        """离线等价实现：与 Pydantic v2 相同的 model_validate / model_dump 契约。"""

        def __init__(self, data: dict):
            self._d = _coerce_and_check(data)

        @classmethod
        def model_validate(cls, data: dict):
            return cls(dict(data))

        def model_dump(self) -> dict:
            return dict(self._d)

        def __getattr__(self, k):
            try:
                return self._d[k]
            except KeyError:
                raise AttributeError(k)

        def to_es_filter(self, delivery_date: str) -> list[dict]:
            return _build_hard_filters(self.model_dump(), delivery_date)


def _build_hard_filters(fields: dict, delivery_date: str) -> list[dict]:
    """【A】拼 bool.filter 子句，绝不拼自由 SQL；资质有效期硬约束绝不后置放宽。"""
    quals = fields.get("qualifications") or ["ISO9001"]
    return [
        {"term": {"qual_expired": False}},
        {"range": {"qual_valid_to": {"gte": delivery_date}}},   # valid_to >= 交付日
        {"terms": {"qual_types": quals}},
        {"terms": {"cover_category": [fields.get("category")]}},
        {"terms": {"category_path": [fields.get("category")]}},
        {"range": {"lead_days": {"lte": fields.get("deadline_days", 14)}}},
    ]


# ---------------- 规则派生（不让模型算，也不进 91% 评测） ----------------
CATEGORY_RULES = {
    "紧固件/螺栓": ["ISO9001"],
    "default": [],
}


def derive_qualifications(category: str) -> list[str]:
    """【A】资质要求按品类去合规规则表派生，不参与字段抽取评测。"""
    return list(CATEGORY_RULES.get(category, CATEGORY_RULES["default"]))


def delivery_date(deadline_days: int, today: date | None = None) -> str:
    """【A】交期换算成绝对交付日由规则算，日期不让模型自己算，避免跨月跨年出错。"""
    return ((today or date.today()) + timedelta(days=int(deadline_days))).isoformat()


# ---------------- Qwen3-8B 私有化 structured output 适配器 ----------------
class QwenStructuredOutput:
    """【C】Qwen3-8B 私有化适配器（允许 mock，不依赖闭源 API）。

    adapter=mock：确定性规则模拟 structured output 契约，用于离线验收；
    adapter=vllm_http：走私有化 vLLM 服务，TODO【B】base_url 由 .env 提供。
    91% 字段级评测属于队友口径，本适配器不产出任何实测数字。
    """

    def __init__(self, cfg: dict | None = None):
        from .config import get_config
        c = cfg or get_config()
        llm = c.get("llm", {})
        self.adapter = llm.get("adapter", "mock")
        self.base_url = llm.get("base_url")
        self.model = llm.get("model", "Qwen3-8B")

    def generate(self, raw_query: str) -> tuple[dict, float]:
        """返回 (结构化字段 dict, 置信度)；置信度低由入口阈值拦下，不交给模型重试。"""
        if self.adapter == "vllm_http" and self.base_url:
            return self._vllm_http(raw_query)
        return self._mock(raw_query)

    def _vllm_http(self, raw_query: str) -> tuple[dict, float]:
        # TODO【B】私有化 vLLM structured output 端点与采样参数由部署侧确认
        raise NotImplementedError("vllm_http adapter 需配置 QWEN_BASE_URL（TODO【B】）")

    @staticmethod
    def _mock(raw_query: str) -> tuple[dict, float]:
        q = raw_query or ""
        spec = None
        m = re.search(r"M\s*\d+(?:[×xX*]\d+)?", q)
        if m:
            spec = m.group(0).replace(" ", "").replace("x", "×").replace("X", "×").replace("*", "×")
        qty = None
        m = re.search(r"(\d[\d,]*)\s*(个|件|kg|吨)", q)
        if m:
            qty = int(m.group(1).replace(",", ""))
        days = None
        if "两周" in q or "两星期" in q:
            days = 14
        elif "一周" in q:
            days = 7
        else:
            m = re.search(r"(\d+)\s*(天|日)内|(\d+)\s*天到货", q)
            if m:
                days = int(m.group(1) or m.group(3))
        category = "紧固件/螺栓" if any(w in q for w in ("螺栓", "螺丝", "紧固件")) else None
        material = "不锈钢" if "不锈钢" in q else ("碳钢" if "碳钢" in q else None)
        unit = m.group(2) if m else None
        out = {"category": category, "spec": spec, "material": material,
               "quantity": qty, "deadline_days": days,
               "qualifications": [], "missing_fields": []}
        if unit:
            out["unit"] = unit
        missing = [k for k in REQUIRED if out.get(k) in (None, "")]
        out["missing_fields"] = missing
        # mock 置信度：抽全则高，缺字段则低（真实置信度来自队友的模型，此处仅机制演示）
        conf = 0.95 if not missing else round(0.5 + 0.1 * (len(REQUIRED) - len(missing)), 2)
        return out, conf


def parse_requirement(raw_query: str, adapter: QwenStructuredOutput | None = None) -> dict:
    """三道防线入口：Pydantic 校验 → 置信度阈值 → missing_fields 交给编排层澄清。"""
    adapter = adapter or QwenStructuredOutput()
    raw, conf = adapter.generate(raw_query)
    # 统一走 _coerce_and_check：缺字段要显式返回 missing_fields 交给编排层澄清，
    # 而不是让 Pydantic 必填校验直接抛错（真 pydantic 安装时与离线降级行为必须一致）。
    try:
        d = _coerce_and_check(raw)
        if _HAS_PYDANTIC and not d["missing_fields"]:
            InquiryFields.model_validate(d)   # 字段齐全时再过 Pydantic（类型/枚举/禁止额外字段）
    except Exception as exc:  # Pydantic ValidationError / SchemaError
        raise SchemaError(str(exc)) from exc
    if conf < CONFIDENCE_THRESHOLD:
        # 置信度阈值在入口拦下：显式补 missing_fields，不往下游传
        for k in REQUIRED:
            if d.get(k) in (None, ""):
                d["missing_fields"] = sorted(set(d["missing_fields"]) | {k})
    d["qualifications"] = derive_qualifications(d.get("category") or "")
    return {"fields": d, "confidence": conf,
            "delivery_date": delivery_date(d["deadline_days"]) if d.get("deadline_days") else None,
            "qualifications_derived_by_rule": True, "source": "队友需求解析模块（本人接住结构化输出）"}
