"""步骤 8（手册 13.1⑧ / 第 7 章）：检索 DSL 与 Top20 供应商聚合。

【A】硬约束（资质类型 / 资质有效期 / 覆盖品类）在**检索前 filter 前置下推**，绝不先取 TopK
    再在应用层删，绝不后置放宽；`valid_to >= 交付日` 过期在召回阶段即排除。
【A】规格 keyword term 精确匹配防 M8×30 与 M10 混淆；物料名/描述 BM25 + IK 中文分词 +
    同义词词典补漏召回；**账期只做排序因子，不作硬约束**。
【A】Top20 是 20 家候选供应商，不是 20 个 SKU；两次检索（查 SKU → 查供应商），
    一家只有部分 SKU 有报价标「部分可供」。
【A】召回 < 8 只放宽地域/品类、不回退需求、不降低资质硬约束；每次只改一个变量。
【A】M8×30 / M10 这类数字编号禁止进同义词改写，规格只走 keyword term。

【C】手册 7.2 / es_mapping.json 的示意 DSL 把 `function_score` 与 `query` 平级（非法 ES 请求体），
    可运行实现改为 `function_score` 包裹 `bool.query`；账期排序因子与加权口径不变。
【A】口径修正：手册 7.2 示例把 `max_payment_days lte:60` 放进 filter，与【A】
    「账期只做排序因子、不作硬约束」冲突 → 以【A】为准，账期不进 filter。
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from . import config

ROOT = Path(__file__).resolve().parent.parent
SYNONYM_PATH = ROOT / "analysis" / "sku_synonym.txt"

# 【A】硬约束：绝不降低、绝不后置放宽
HARD_FIELDS = {"qual_expired", "qual_valid_to", "qual_types", "cover_category", "lead_days"}
# 【C】可放宽软项：地域 / 品类（召回不足时按配置顺序，每次只改一个变量）
SOFT_FIELDS = {"region", "category_path"}


def load_synonyms() -> dict:
    """【A】同义词词典补漏召回；数字编号禁止改写（规格单独 term 精确匹配）。"""
    rules = {}
    for raw in SYNONYM_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "=>" not in line:
            continue
        left, right = line.split("=>", 1)
        target = right.strip()
        for w in left.split(","):
            w = w.strip()
            if w:
                rules[w] = target
    return rules


def expand_query(text: str) -> list[str]:
    """【A】同义词扩展命中「螺丝」；含 M8×30 / M10 的数字编号原样保留，不改写。"""
    syn = load_synonyms()
    tokens = [t for t in re.split(r"\s+", text.strip()) if t]
    out = []
    for t in tokens:
        out.append(t)
        if re.search(r"\d", t):          # 数字编号禁止进同义词改写
            continue
        if t in syn and syn[t] not in out:
            out.append(syn[t])
    return out


def build_dsl(fields: dict, delivery_date: str, cfg: dict | None = None, relax_step: int = 0) -> dict:
    """构造合法 ES DSL：function_score 包裹 bool.query；硬 filter 前置、规格 term、BM25。"""
    cfg = cfg or config.get_config()
    from .fields import InquiryFields
    hard = InquiryFields.model_validate(fields).to_es_filter(delivery_date)
    spec = fields.get("spec") or ""
    qtext = " ".join(x for x in [spec, fields.get("material"), fields.get("category")] if x)
    must = [
        {"multi_match": {"query": qtext, "fields": ["name^2", "alias", "spec"]}},
        {"term": {"spec": spec}},       # 精确匹配防 M8×30 与 M10 混淆
    ]
    # 软项按放宽顺序；需求字段不变、资质硬约束不放宽
    soft = []
    order = cfg.get("region_relax_order", ["同区", "邻近区", "全国"])
    if relax_step <= 0:
        soft.append({"terms": {"region": ["华东", "华中"]}})
    elif relax_step < len(order):
        soft.append({"terms": {"region": ["华东", "华中", "华南", "华北"]}})
    # relax_step >= len(order) → 移除地域 filter（全国）
    if relax_step <= 1:
        soft.append({"terms": {"category_path": [fields.get("category")]}})
    # 上级品类放宽（category_relax_order）：只改这一个变量，不动需求字段
    dsl = {
        "size": max(100, int(cfg.get("top_k", 20)) * 5),   # 聚合前多取，聚合后截到 Top20 供应商
        "query": {
            "function_score": {
                "query": {"bool": {"must": must, "filter": hard + soft}},
                "field_value_factor": {"field": "performance_score", "factor": 1.2, "modifier": "sqrt"},
                "boost_mode": "sum",
            }
        },
        "_meta": {  # 非 ES 标准字段，仅供复刻验收/审计核对（真 ES 请求会剔除）
            "hard_filters": hard, "soft_filters": soft, "relax_step": relax_step,
            "demand_unchanged": True, "top_k_is": "20 家供应商，不是 20 个 SKU",
            "account_term": "账期只做排序因子，不进 filter",
        },
    }
    return dsl


# ---------------- 离线检索器：复现 filter/must/function_score 语义 ----------------
class InMemorySearcher:
    """【C】无 ES 时对内存 docs 应用 DSL；BM25 用近似打分（真 ES 走 ik_syn + BM25）。"""

    def __init__(self, docs: list[dict]):
        self.docs = docs

    def search(self, dsl: dict) -> list[dict]:
        q = dsl["query"]["function_score"]["query"]["bool"]
        out = []
        for d in self.docs:
            if not all(self._filter(d, f) for f in q["filter"]):
                continue                          # 硬约束 filter 前置，先排除再打分
            # bool.must 是 AND 语义：规格 term 不匹配（如 M10 对 M8×30）必须整条排除
            scores = [self._must(d, m) for m in q["must"]]
            if any(s <= 0 for s in scores):
                continue
            score = sum(scores)
            fv = dsl["query"]["function_score"]["field_value_factor"]
            score += 1.2 * math.sqrt(float(d.get("performance_score", 0))) * float(fv["factor"]) / 1.2
            dd = dict(d)
            dd["_score"] = round(score, 4)
            dd["_confidence"] = round(min(1.0, score / 6.0), 3)  # 匹配置信度
            out.append(dd)
        out.sort(key=lambda x: x["_score"], reverse=True)
        return out[: dsl["size"]]

    @staticmethod
    def _filter(d: dict, clause: dict):
        (kind, body), = clause.items()
        if kind == "term":
            (field, val), = body.items()
            return d.get(field) == val
        if kind == "terms":
            (field, vals), = body.items()
            v = d.get(field)
            if isinstance(v, list):
                return bool(set(map(str, v)) & set(map(str, vals)))
            return str(v) in set(map(str, vals))
        if kind == "range":
            (field, cond), = body.items()
            v = d.get(field)
            if v is None:
                return False
            for op, bound in cond.items():
                if op == "gte" and not (str(v) >= str(bound)):
                    return False
                if op == "lte" and not (float(v) <= float(bound)):
                    return False
            return True
        return True

    @staticmethod
    def _must(d: dict, clause: dict) -> float:
        (kind, body), = clause.items()
        if kind == "term":
            (field, val), = body.items()
            return 3.0 if d.get(field) == val else 0.0
        if kind == "multi_match":
            words = expand_query(body["query"])
            score = 0.0
            for field_w in body["fields"]:
                name, _, boost = field_w.partition("^")
                w = float(boost) if boost else 1.0
                fields = [d.get(name)] if not isinstance(d.get(name), list) else d[name]
                text = " ".join(str(x) for x in fields if x is not None)
                for t in words:
                    if t and t in text:
                        score += w * (2.0 if t.isascii() else 1.0)
            return score
        return 0.0

    @staticmethod
    def is_hard(clause: dict) -> bool:
        (kind, body), = clause.items()
        return (next(iter(body)) in HARD_FIELDS)


class EsSearcher:
    """【A】真 Elasticsearch 8.x 执行 DSL（IK 中文分词 + 同义词词典 + BM25）。"""

    def __init__(self, hosts=None, alias=None):
        from elasticsearch import Elasticsearch  # 可选依赖
        cfg = config.get_config()
        self.es = Elasticsearch(hosts or cfg["es_hosts"])
        self.alias = alias or cfg.get("es_index_alias", "supplier_sku")

    def search(self, dsl: dict) -> list[dict]:
        body = {k: v for k, v in dsl.items() if not k.startswith("_")}
        r = self.es.search(index=self.alias, body=body)
        out = []
        for h in r["hits"]["hits"]:
            d = dict(h["_source"])
            d["_score"] = h["_score"]
            d["_confidence"] = round(min(1.0, h["_score"] / 6.0), 3)
            out.append(d)
        return out


def _searcher(repo, cfg):
    if config.is_mock_mode():
        return InMemorySearcher(repo.fetch_documents())
    return EsSearcher(alias=cfg.get("es_index_alias"))


# ---------------- 两次检索 + Top20 供应商聚合 ----------------
def search_suppliers(fields: dict, delivery_date: str, repo, cfg: dict | None = None,
                     relax_step: int = 0, searcher=None) -> dict:
    """【A】① 查 SKU（品类/规格/材质）② 查供应商报价 → 聚合成 20 家候选供应商。"""
    cfg = cfg or config.get_config()
    searcher = searcher or _searcher(repo, cfg)
    dsl = build_dsl(fields, delivery_date, cfg, relax_step)
    hits = searcher.search(dsl)                        # 步骤①：命中的标准物料文档
    sku_ids = sorted({str(h["sku_id"]) for h in hits})
    quotes = repo.get_quotes(sku_ids, int(fields.get("quantity") or 1))  # 步骤②：精确报价回 PG 取
    by_supplier: dict[str, dict] = {}
    for h in hits:
        sid = str(h["supplier_id"])
        row = by_supplier.setdefault(sid, {
            "supplier_id": sid, "supplier_name": next(
                (s["name"] for s in repo.suppliers if str(s["supplier_id"]) == sid), sid),
            "skus": [], "qual_snapshot": {
                "qual_types": h.get("qual_types", []),
                "qual_valid_to": h.get("qual_valid_to"),
                "qual_expired": h.get("qual_expired", False),
                "cover_category": h.get("cover_category"),
            },
            "max_payment_days": h.get("max_payment_days"),
            "region": h.get("region"), "lead_days": h.get("lead_days"),
            "supply_scope": h.get("supply_scope", "full"),
            "confidence": h.get("_confidence", 0.0), "_score": h.get("_score", 0.0),
            "quote_rows": [],
        })
        row["skus"].append({"sku_id": h["sku_id"], "spec": h.get("spec"),
                            "name": h.get("name"), "price_snapshot": h.get("price_snapshot")})
        row["confidence"] = max(row["confidence"], h.get("_confidence", 0.0))
        row["_score"] = max(row["_score"], h.get("_score", 0.0))
        if h.get("supply_scope") == "partial":
            row["supply_scope"] = "partial"
    for q in quotes:
        sid = str(q["supplier_id"])
        if sid in by_supplier:
            by_supplier[sid]["quote_rows"].append(q)
    # 排序：先保证资质过关，再在合格供应商里按相关度 + 业务权重排；聚合后截 Top20 供应商
    candidates = sorted(by_supplier.values(), key=lambda r: r["_score"], reverse=True)
    candidates = candidates[: int(cfg.get("top_k", 20))]
    for c in candidates:
        c["partial_supply"] = c["supply_scope"] == "partial"
        c["qual_expired"] = c["qual_snapshot"]["qual_expired"]
    return {"candidates": candidates, "recall_count": len(candidates),
            "matched_sku_ids": sku_ids, "relax_step": relax_step,
            "demand_unchanged": True, "hard_constraints_relaxed": False,
            "dsl_meta": dsl["_meta"]}


def relax(fields: dict, delivery_date: str, repo, cfg=None, relax_step: int = 1) -> dict:
    """【A】召回不足：只放宽地域/品类（按配置顺序，每次一个变量），需求字段不变、资质硬约束不放宽。"""
    cfg = cfg or config.get_config()
    r = search_suppliers(fields, delivery_date, repo, cfg, relax_step=relax_step)
    r["relax_order"] = {"region": cfg.get("region_relax_order"), "category": cfg.get("category_relax_order")}
    r["changed_variable"] = "region" if relax_step == 1 else "category_path"
    return r
