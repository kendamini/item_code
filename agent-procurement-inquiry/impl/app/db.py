"""数据访问层：PostgreSQL 源库 + 离线内存 Repository（MOCK_MODE=1）。

对应手册 3.1 / 3.3 / 6.3 / 8.5。
【A】报价/资质主数据在 PostgreSQL（事务数据）；ES 只放 price_snapshot 用于粗筛排序，
    精确报价回 PostgreSQL 取；PG 是源库，增量同步用 updated_at 水位线，规模变大改 CDC / 逻辑复制。
【A】工具内部不接受自由 SQL，只接受结构化参数；历史报价工具用只读账号。
【C】InMemoryRepository 仅用于复刻离线验收，不是生产实现。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

try:
    import psycopg  # type: ignore
except ImportError:
    psycopg = None

from .config import get_config, is_mock_mode
from .demo_fixtures import build_demo_fixtures


def args_hash(tool: str, args: dict) -> str:
    """动作台账 / 去重的 (tool, args) 哈希（8.4 网关留痕口径）。"""
    return hashlib.sha256(
        (tool + ":" + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)).encode("utf-8")
    ).hexdigest()[:32]


class InMemoryRepository:
    """离线内存实现：用程序化样例跑通确定性逻辑与 13.2 验收用例。"""

    def __init__(self, fixtures: dict | None = None):
        f = fixtures or build_demo_fixtures()
        self.skus = f["skus"]
        self.suppliers = f["suppliers"]
        self.docs = f["supplier_sku"]
        self.qualifications = f["qualifications"]
        self.quotes = f["quotes"]
        self.price_history = f["price_history"]
        self.idempotency: dict[str, dict] = {}
        self.quote_responses: dict[tuple, dict] = {}
        self.action_ledger: list[dict] = []
        self.audit_log: list[dict] = []
        self.inquiries: dict[str, dict] = {}
        self._seq = 10000

    # ---- ES 文档来源（供应商 × 可供物料粒度；同步任务写入，检索只读） ----
    def fetch_documents(self) -> list[dict]:
        return [dict(d) for d in self.docs]

    # ---- 价格库：只读账号语义，结构化参数，不接受自由 SQL ----
    def get_price_library(self, sku_id: str, quantity: int, window_months: int = 12):
        """【A】同规格、近 12 个月、按采购量加权、与归一化后同口径的历史成交均价。
        缺记录 → 返回 None（「缺基准」，绝不猜均价）。"""
        cutoff = datetime.now(timezone.utc) - timedelta(days=30 * window_months)
        rows = []
        for r in self.price_history:
            if r["sku_id"] != sku_id:
                continue
            try:
                at = datetime.fromisoformat(r["deal_at"])
            except ValueError:
                at = datetime.now(timezone.utc)
            if at >= cutoff:
                rows.append(r)
        if not rows:
            return None
        wsum = sum(r["deal_qty"] for r in rows)
        avg = sum(r["deal_price"] * r["deal_qty"] for r in rows) / wsum
        deals = [{"deal_price": r["deal_price"], "deal_qty": r["deal_qty"], "deal_at": r["deal_at"]} for r in rows]
        return {"sku_id": sku_id, "avg_price": round(avg, 4), "deals": deals,
                "weighted_by_qty": True, "window_months": window_months, "query_qty": quantity}

    def get_qualifications(self, supplier_id: str, category_path: str) -> list[dict]:
        return [dict(q) for q in self.qualifications
                if q["supplier_id"] == str(supplier_id) and q["category_path"] == category_path]

    def get_quotes(self, sku_ids: list[str], quantity: int, valid_at: str | None = None) -> list[dict]:
        """精确报价回 PostgreSQL 取；只接受结构化参数（sku_id 集合）。"""
        wanted = set(map(str, sku_ids))
        return [dict(q) for q in self.quotes if str(q["sku_id"]) in wanted
                and q["min_qty"] <= quantity]

    # ---- 幂等 / 回价（幂等键固定 供应商ID + 询价单号） ----
    def get_idempotency(self, key: str):
        return self.idempotency.get(key)

    def set_idempotency(self, key: str, status: str, result_ref: str | None = None):
        row = self.idempotency.get(key, {"idem_key": key, "created_at": datetime.now(timezone.utc).isoformat()})
        row.update({"status": status, "result_ref": result_ref})
        self.idempotency[key] = row
        return row

    def receive_quote(self, supplier_id, inquiry_id, payload: dict) -> dict:
        """【A】重复回价覆盖同一条并记 version+1；乱序按 ID 归位，不按到达顺序拼。"""
        key = (str(supplier_id), str(inquiry_id))
        prev = self.quote_responses.get(key)
        version = (prev["version"] + 1) if prev else 1
        row = {"supplier_id": key[0], "inquiry_id": key[1], "version": version,
               "payload": payload, "received_at": datetime.now(timezone.utc).isoformat()}
        self.quote_responses[key] = row
        return {"version": version, "supplier_id": key[0], "inquiry_id": key[1],
                "out_of_order": bool(prev)}

    def get_quote_responses(self, inquiry_id) -> list[dict]:
        return [dict(r) for r in self.quote_responses.values() if str(r["inquiry_id"]) == str(inquiry_id)]

    # ---- 动作台账 / 审计留痕 ----
    def append_action_ledger(self, thread_id: str, action: str, idem_key: str, hash_: str):
        self._seq += 1
        row = {"id": self._seq, "thread_id": thread_id, "action": action,
               "idem_key": idem_key, "args_hash": hash_,
               "created_at": datetime.now(timezone.utc).isoformat()}
        self.action_ledger.append(row)
        return row

    def append_audit_log(self, **kw):
        self._seq += 1
        row = {"id": self._seq, "created_at": datetime.now(timezone.utc).isoformat(), **kw}
        self.audit_log.append(row)
        return row

    def save_inquiry(self, inquiry: dict):
        self.inquiries[inquiry["task_id"]] = dict(inquiry)
        return inquiry

    def get_inquiry(self, task_id: str):
        return self.inquiries.get(task_id)


class PostgresRepository(InMemoryRepository):
    """【A】真实 PostgreSQL 实现：参数化 SQL，无自由 SQL 拼接；关键读取走只读连接。"""

    def __init__(self, dsn: str, readonly_dsn: str | None = None):
        super().__init__()
        if psycopg is None:
            raise RuntimeError("psycopg 未安装：pip install 'psycopg[binary,pool]'，或使用 MOCK_MODE=1")
        self.dsn = dsn
        self.readonly_dsn = readonly_dsn or dsn

    def _conn(self, readonly: bool = False):
        return psycopg.connect(self.readonly_dsn if readonly else self.dsn)

    def fetch_documents(self) -> list[dict]:
        # 同步视图：供应商 × 可供物料粒度（见 scripts/sync_es.py 的 supplier_sku_view）
        with self._conn(readonly=True) as c, c.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute("SELECT * FROM supplier_sku_view")
            return [dict(r) for r in cur.fetchall()]

    def get_price_library(self, sku_id: str, quantity: int, window_months: int = 12):
        with self._conn(readonly=True) as c, c.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute("""
                SELECT deal_price, deal_qty, deal_at FROM price_history
                WHERE sku_id = %s AND deal_at > now() - (%s || ' months')::interval
            """, (int(sku_id) if str(sku_id).isdigit() else sku_id, window_months))
            rows = cur.fetchall()
        if not rows:
            return None
        wsum = sum(float(r["deal_qty"]) for r in rows)
        avg = sum(float(r["deal_price"]) * float(r["deal_qty"]) for r in rows) / wsum
        deals = []
        for r in rows:
            d = dict(r)
            d["deal_price"] = float(d["deal_price"])
            d["deal_qty"] = int(d["deal_qty"])
            deals.append(d)
        return {"sku_id": sku_id, "avg_price": round(avg, 4),
                "deals": deals, "weighted_by_qty": True,
                "window_months": window_months, "query_qty": quantity}

    def get_qualifications(self, supplier_id: str, category_path: str) -> list[dict]:
        with self._conn(readonly=True) as c, c.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute("SELECT * FROM qualification WHERE supplier_id=%s AND category_path=%s",
                        (supplier_id, category_path))
            return [dict(r) for r in cur.fetchall()]

    def get_quotes(self, sku_ids: list[str], quantity: int, valid_at: str | None = None) -> list[dict]:
        if not sku_ids:
            return []
        with self._conn(readonly=True) as c, c.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute("""
                SELECT * FROM quote
                WHERE sku_id = ANY(%s) AND min_qty <= %s AND valid_to > now()
            """, (list(map(str, sku_ids)), quantity))
            # PG NUMERIC 经 psycopg 返回 Decimal，与归一化里的 float 混用会 TypeError；在访问层统一转 float
            out = []
            for r in cur.fetchall():
                d = dict(r)
                for k in ("unit_price", "tax_rate", "freight", "performance_score"):
                    if d.get(k) is not None:
                        d[k] = float(d[k])
                out.append(d)
            return out

    def receive_quote(self, supplier_id, inquiry_id, payload: dict) -> dict:
        """【A】幂等键 = 供应商ID + 询价单号；ON CONFLICT 覆盖同一条并 version+1。"""
        with self._conn() as c, c.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute("""
                INSERT INTO quote_response(supplier_id, inquiry_id, version, payload)
                VALUES(%s, %s, 1, %s)
                ON CONFLICT (supplier_id, inquiry_id)
                DO UPDATE SET version = quote_response.version + 1,
                              payload = EXCLUDED.payload,
                              received_at = now()
                RETURNING version
            """, (supplier_id, inquiry_id, json.dumps(payload, ensure_ascii=False)))
            version = cur.fetchone()["version"]
        return {"version": version, "supplier_id": str(supplier_id),
                "inquiry_id": str(inquiry_id), "out_of_order": version > 1}

    def append_action_ledger(self, thread_id, action, idem_key, hash_):
        with self._conn() as c, c.cursor() as cur:
            cur.execute("""INSERT INTO action_ledger(id, thread_id, action, idem_key, args_hash)
                           VALUES((SELECT COALESCE(MAX(id),0)+1 FROM action_ledger),%s,%s,%s,%s)""",
                        (thread_id, action, idem_key, hash_))
        return {"thread_id": thread_id, "action": action, "idem_key": idem_key, "args_hash": hash_}

    def append_audit_log(self, **kw):
        with self._conn() as c, c.cursor() as cur:
            cur.execute("""INSERT INTO audit_log(id, trace_id, session_id, user_id, tool,
                           args_masked, return_code, cost_ms, retried, idem_key)
                           VALUES((SELECT COALESCE(MAX(id),0)+1 FROM audit_log),
                                  %s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (kw.get("trace_id"), kw.get("session_id"), kw.get("user_id"),
                         kw.get("tool"), json.dumps(kw.get("args_masked"), ensure_ascii=False),
                         kw.get("return_code"), kw.get("cost_ms"), kw.get("retried", False),
                         kw.get("idem_key")))
        return kw

    def set_idempotency(self, key, status, result_ref=None):
        with self._conn() as c, c.cursor() as cur:
            cur.execute("""INSERT INTO idempotency(idem_key,status,result_ref) VALUES(%s,%s,%s)
                           ON CONFLICT (idem_key) DO UPDATE SET status=EXCLUDED.status,
                             result_ref=EXCLUDED.result_ref""", (key, status, result_ref))
        return {"idem_key": key, "status": status, "result_ref": result_ref}

    def save_inquiry(self, inquiry: dict):
        with self._conn() as c, c.cursor() as cur:
            cur.execute("""INSERT INTO inquiry_order(inquiry_id,task_id,thread_id,fields_json,deadline_at,status)
                           VALUES(%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (task_id) DO NOTHING""",
                        (inquiry["inquiry_id"], inquiry["task_id"], inquiry["thread_id"],
                         json.dumps(inquiry["fields_json"], ensure_ascii=False),
                         inquiry["deadline_at"], inquiry["status"]))
        return inquiry

    def get_inquiry(self, task_id: str):
        with self._conn(readonly=True) as c, c.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute("SELECT * FROM inquiry_order WHERE task_id=%s", (task_id,))
            r = cur.fetchone()
            return dict(r) if r else None


_REPO = None


def get_repository():
    global _REPO
    if _REPO is None:
        cfg = get_config()
        if is_mock_mode():
            _REPO = InMemoryRepository()
        else:
            _REPO = PostgresRepository(cfg["pg_dsn"])
    return _REPO
