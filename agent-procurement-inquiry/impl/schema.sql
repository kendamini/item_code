-- 智能采购询价 Agent 系统 · PostgreSQL 建表
-- 对应主文档 3.1；机制与口径为【A｜材料确认】，具体表名字段为【C｜复刻设计】
-- 关键口径：报价/资质主数据在 PG（事务数据）；ES 只放 price_snapshot 用于粗筛排序；
--           PG 是源库，updated_at 做水位线增量同步到 ES；权限与硬约束在检索前 filter 前置下推。

CREATE TABLE supplier (
  supplier_id       BIGINT PRIMARY KEY,
  name              TEXT NOT NULL,
  region            TEXT NOT NULL,
  max_payment_days  INT NOT NULL,
  performance_score NUMERIC(5,2),
  updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE sku (
  sku_id        BIGINT PRIMARY KEY,
  category_path TEXT NOT NULL,
  spec          TEXT NOT NULL,
  material      TEXT,
  name          TEXT NOT NULL,
  alias         TEXT[],
  unit          TEXT NOT NULL,
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE supplier_sku (
  supplier_id  BIGINT REFERENCES supplier,
  sku_id       BIGINT REFERENCES sku,
  supply_scope TEXT NOT NULL DEFAULT 'full',   -- full / partial
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (supplier_id, sku_id)
);

CREATE TABLE qualification (
  qualification_id BIGINT PRIMARY KEY,
  supplier_id      BIGINT REFERENCES supplier,
  qual_type        TEXT NOT NULL,
  category_path    TEXT NOT NULL,
  valid_from       DATE NOT NULL,
  valid_to         DATE NOT NULL,
  version          INT NOT NULL DEFAULT 1,
  is_expired       BOOLEAN NOT NULL DEFAULT false,
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_qual ON qualification(supplier_id, qual_type, category_path, version);

CREATE TABLE quote (
  quote_id     BIGINT PRIMARY KEY,
  supplier_id  BIGINT REFERENCES supplier,
  sku_id       BIGINT REFERENCES sku,
  min_qty      INT NOT NULL,
  unit_price   NUMERIC(12,4) NOT NULL,
  tax_included BOOLEAN NOT NULL,
  tax_rate     NUMERIC(5,4),
  freight      NUMERIC(12,2) DEFAULT 0,
  payment_days INT NOT NULL,
  lead_days    INT NOT NULL,
  valid_from   TIMESTAMPTZ NOT NULL,
  valid_to     TIMESTAMPTZ NOT NULL,
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_quote_lookup ON quote(sku_id, supplier_id, min_qty, valid_to);

CREATE TABLE price_history (
  id         BIGINT PRIMARY KEY,
  sku_id     BIGINT REFERENCES sku,
  deal_price NUMERIC(12,4) NOT NULL,
  deal_qty   INT NOT NULL,
  deal_at    TIMESTAMPTZ NOT NULL
);

CREATE TABLE inquiry_order (
  inquiry_id  BIGINT PRIMARY KEY,
  task_id     TEXT UNIQUE NOT NULL,
  thread_id   TEXT UNIQUE NOT NULL,
  fields_json JSONB NOT NULL,
  deadline_at TIMESTAMPTZ NOT NULL,
  status      TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 幂等键 = 供应商ID + 询价单号（业务语义生成，绝不随机 UUID）
CREATE TABLE quote_response (
  supplier_id  BIGINT,
  inquiry_id   BIGINT,
  version      INT NOT NULL DEFAULT 1,
  payload      JSONB NOT NULL,
  received_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (supplier_id, inquiry_id)
);

CREATE TABLE idempotency (
  idem_key   TEXT PRIMARY KEY,
  status     TEXT NOT NULL,
  result_ref TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE action_ledger (
  id         BIGINT PRIMARY KEY,
  thread_id  TEXT NOT NULL,
  action     TEXT NOT NULL,
  idem_key   TEXT NOT NULL,
  args_hash  TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 网关调用留痕：一行结构化日志，写入前脱敏
CREATE TABLE audit_log (
  id          BIGINT PRIMARY KEY,
  trace_id    TEXT,
  session_id  TEXT,
  user_id     TEXT,
  tool        TEXT NOT NULL,
  args_masked JSONB,
  return_code TEXT,
  cost_ms     INT,
  retried     BOOLEAN DEFAULT false,
  idem_key    TEXT,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ES 文档同步视图：供应商 × 可供物料粒度（app/db.py PostgresRepository.fetch_documents 依赖）
-- 把资质快照、账期、交期、价格粗筛值聚合成一条 _source，updated_at 作为水位线。
CREATE OR REPLACE VIEW supplier_sku_view AS
SELECT
  (ss.supplier_id::text || ':' || sk.sku_id::text)                       AS doc_id,
  ss.supplier_id::text                                                    AS supplier_id,
  sk.sku_id::text                                                         AS sku_id,
  sk.category_path, sk.spec, sk.material, sk.name, sk.alias,
  ARRAY[q.qual_type]                                                      AS qual_types,
  q.valid_to::text                                                        AS qual_valid_to,
  COALESCE(q.is_expired, false)                                           AS qual_expired,
  q.category_path                                                         AS cover_category,
  s.max_payment_days, s.region, s.performance_score,
  qt.lead_days, qt.unit_price                                             AS price_snapshot,
  ss.supply_scope,
  to_char(GREATEST(ss.updated_at, sk.updated_at, s.updated_at,
                   COALESCE(q.updated_at, ss.updated_at)) AT TIME ZONE 'Asia/Shanghai',
          'YYYY-MM-DD"T"HH24:MI:SS') || '+08:00'                          AS updated_at
FROM supplier_sku ss
JOIN sku       sk ON sk.sku_id      = ss.sku_id
JOIN supplier  s  ON s.supplier_id  = ss.supplier_id
LEFT JOIN qualification q ON q.supplier_id = ss.supplier_id
                         AND q.category_path = sk.category_path
LEFT JOIN LATERAL (
  SELECT lead_days, unit_price FROM quote
  WHERE supplier_id = ss.supplier_id AND sku_id = ss.sku_id AND min_qty = 1
  LIMIT 1
) qt ON true;
