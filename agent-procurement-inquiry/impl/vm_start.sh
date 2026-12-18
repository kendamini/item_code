#!/usr/bin/env bash
# 智能采购询价 Agent 系统 · 复刻工程基础设施一键启动（虚拟机 root 执行）
# 生成自 F://qiyecaigou_demo//impl；只起 PostgreSQL 16 + Elasticsearch 8.13.4，不改业务代码。
set -euo pipefail
BASE=/opt/qiyecaigou
mkdir -p "$BASE/analysis"
cd "$BASE"
echo "== [1/6] 写 compose / schema / 同义词词典 =="
cat > docker-compose.yml <<'QCY_EOF'
# 复刻工程基础设施：PostgreSQL（源库 / 报价 / 资质 / checkpoint / 审计）+ Elasticsearch 8.x
# 对应手册 3.1 / 3.2 / 12.2。
# IK 中文分词插件需在 ES 镜像内安装（版本与 ES 严格一致），见 impl/README.md 启动命令；
# 未装 IK 时 scripts/init_db.py 会降级为等价 analyzer 并打印降级说明，同义词词典仍生效。
version: "3.9"

services:
  postgres:
    image: postgres:16
    container_name: qiyecaigou-pg
    environment:
      POSTGRES_DB: qiyecaigou
      POSTGRES_USER: qiyecaigou
      POSTGRES_PASSWORD: qiyecaigou
      TZ: Asia/Shanghai
    ports:
      - "5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./schema.sql:/docker-entrypoint-initdb.d/01_schema.sql:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U qiyecaigou -d qiyecaigou"]
      interval: 5s
      retries: 10

  elasticsearch:
    image: docker.elastic.co/elasticsearch/elasticsearch:8.13.4
    container_name: qiyecaigou-es
    environment:
      - discovery.type=single-node
      - xpack.security.enabled=false
      - ES_JAVA_OPTS=-Xms1g -Xmx1g
    ports:
      - "9200:9200"
    volumes:
      - esdata:/usr/share/elasticsearch/data
      # synonyms_path "analysis/sku_synonym.txt" 相对 ES config 目录
      - ./analysis:/usr/share/elasticsearch/config/analysis:ro
    healthcheck:
      test: ["CMD-SHELL", "curl -s http://localhost:9200/_cluster/health | grep -q status"]
      interval: 10s
      retries: 20

volumes:
  pgdata:
  esdata:
QCY_EOF
cat > schema.sql <<'QCY_EOF'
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
QCY_EOF
cat > analysis/sku_synonym.txt <<'QCY_EOF'
# 同义词词典（对应主文档 3.2 / 7.1）
# 【A】机制：同义词词典补漏召回，"螺栓/螺丝" 这类同义表述靠词典兜住。
# 硬要求：M8×30 / M10 这类数字编号禁止改写，规格只走 keyword term 精确匹配。
螺栓, 螺丝, 六角头螺栓 A2-70 => 螺栓
不锈钢螺栓, 不锈钢螺丝 => 不锈钢螺栓
QCY_EOF

echo "== [2/6] 系统参数（ES 8 在 Linux 必需） =="
sysctl -w vm.max_map_count=262144 >/dev/null 2>&1 || echo "  sysctl 设置失败（容器已能启动可忽略）"

echo "== [预检] docker / compose 可用性 =="
if ! command -v docker >/dev/null 2>&1; then
  echo "[失败] 找不到 docker 命令。确认在虚拟机 root 终端执行：which docker / sudo docker --version"
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "[失败] 连不上 Docker daemon：systemctl status docker / sudo systemctl start docker"
  exit 1
fi
if docker compose version >/dev/null 2>&1; then
  COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE="docker-compose"   # v1 独立二进制兼容
else
  echo "[失败] 没有 compose 子命令：装 docker-compose-plugin，或装 docker-compose 后重跑"
  exit 1
fi
echo "  $(docker --version) | compose: $($COMPOSE version)"

echo "== [3/6] 启动 PG + ES =="
$COMPOSE up -d

echo "== [4/6] 等待健康 =="
for i in $(seq 1 40); do
  if curl -sf http://localhost:9200/_cluster/health >/dev/null 2>&1 &&      docker exec qiyecaigou-pg pg_isready -U qiyecaigou -d qiyecaigou >/dev/null 2>&1; then
    echo "  两个服务已就绪"; break
  fi
  sleep 3
done

echo "== [5/6] IK 中文分词插件（版本须严格为 8.13.4） =="
if docker exec qiyecaigou-es bin/elasticsearch-plugin list 2>/dev/null | grep -q analysis-ik; then
  echo "  已安装，跳过"
else
  docker exec -i qiyecaigou-es bin/elasticsearch-plugin install --batch     https://get.infini.cloud/elasticsearch/analysis-ik/8.13.4     && docker restart qiyecaigou-es || echo "  IK 安装失败：init_db.py 会降级为 standard+同义词并留痕，不影响起服务"
  for i in $(seq 1 30); do curl -sf http://localhost:9200/_cluster/health >/dev/null 2>&1 && break; sleep 3; done
fi

echo "== [6/6] 验证结果 =="
$COMPOSE ps
echo "--- ES 健康 ---"; curl -s http://localhost:9200/_cluster/health; echo
echo "--- ES 插件 ---"; docker exec qiyecaigou-es bin/elasticsearch-plugin list || true
echo "--- PG 表（应 11 张；空卷首次初始化才执行 01_schema.sql） ---"
docker exec qiyecaigou-pg psql -U qiyecaigou -d qiyecaigou -c '\dt' || true
echo
echo "若表为空：$COMPOSE down -v && bash $0（清卷重建）"
echo "下一步（Windows 本机）：显式 set/export PG_DSN、ES_HOSTS 指向 192.168.88.101，MOCK_MODE=0；.env 不生效"
