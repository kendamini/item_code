# 智能采购询价 Agent 系统 · 复刻实现手册

> **目标**：只靠这份文档，能把「智能采购询价 Agent 系统」从零重新做出来，并且每个设计决策都能讲出「选了什么 / 否了什么 / 为什么」。
> **来源**：从 `C:\Users\Admin1\Desktop\简历面试\飞书\修订后\` 的 00/01/02/03/04/05/07/08 共 8 份材料中抽出采购项目全部细节，去重、对齐口径后重组。
> **项目时间**：2026.06 - 2026.11（6 个月）｜**团队**：3 人小组（算法 + 后端 + 采购顾问）
> **技术栈**：LangGraph、Elasticsearch、MCP、PostgreSQL、Pydantic、FastAPI、Qwen3-8B

---

## 0. 怎么用这份文档（先读）

### 0.1 口径分级（**最重要**）

复刻需要具体字段名、参数值和代码骨架，但面试口径不能编。全文用三级标注把这两件事分开：

| 标记 | 含义 | 能不能当面试口径讲 |
|---|---|---|
| **【A｜材料确认】** | 简历 / 逐字稿 / 表述文档 / 题库 / 精讲详答里明确写过的 | ✅ 直接讲，是项目真实口径 |
| **【B｜补全待换】** | 材料里标了【补全】/【填】，是按企业落地默认值补的 | ⚠️ 上场前换成实测；换不出就说「这几个数我需要核一下」，**绝不把补全值当实测** |
| **【C｜复刻设计】** | 本手册为「能重新做出来」补的具体实现：表名、字段名、代码骨架、参数默认值 | ❌ **不是简历口径，面试不要当实测讲**。被问「你们表怎么建的」，答「按我理解的落地方式」或直接讲机制 |

> 【C】只解决「怎么做出来」，不修改任何【A】口径。**复刻出来的系统和简历里那套，架构、机制、数字、边界必须完全一致**，否则面试资料之间会再次出现口径冲突。

### 0.2 职责边界（复刻时也别揽活）

| 模块 | 谁负责 | 复刻时的处理 |
|---|---|---|
| LangGraph State 与条件边、PostgresSaver 恢复策略、ES 索引 schema 与查询 DSL、MCP 工具网关与品类级行权限/留痕 | **本人（算法岗）** | 本手册第 5、6、7、8 章是主线，要能下钻到代码 |
| 需求解析模型部分（Qwen3-8B / Pydantic Schema / 91% 评测） | 组里另一位同学 | 第 4 章「我了解边界 + 接住结构化输出」 |
| 比价归一化规则、历史均价口径、30% 阈值、资金成本率 r | 采购顾问与队友 | 第 9 章「我接住归一化结果，标红后走人工复核分支」 |
| FastAPI 服务、ES 集群、部署、PostgreSQL 数据接入 | 后端 | 第 12 章给接口契约与部署约定 |
| 评测集统计口径（覆盖率/复核率） | 项目整体成果 | 讲「我负责的检索与编排是这两个数字的主要来源」，不说「评测是我一个人做的」 |

**边界金句**（材料原口径）：
> 「需求解析的模型部分、比价归一化规则是组里另一位同学和采购顾问一起做的，我这边接住它们的结构化输出；检索工具是我和后端一起做的——索引 schema 我定，查询 DSL 我写，服务由后端包。」

### 0.3 复刻路线速览

```
① 建 PG 表与 ES 索引 → ② 灌 20 万 SKU / 8000 家供应商的样例数据
→ ③ 定义 State 与 8 个节点 → ④ 写条件边纯函数（四类判定）
→ ⑤ 接 PostgresSaver + interrupt + thread_id 恢复
→ ⑥ 实现 4 类 MCP tools 与网关（权限/留痕/参数校验）
→ ⑦ 实现检索 DSL（硬约束前置 + 规格 term + 同义词）
→ ⑧ 实现归一化纯函数与异常检测
→ ⑨ 实现报告渲染与询价单
→ ⑩ 建评测集、跑 500 单回测、对账所有数字
→ ⑪ 按第 13 章验收清单逐条验
```

---

## 1. 项目定义与边界

### 1.1 业务痛点（方向已核准）

**【A｜材料确认】** 制造企业采购询价依赖人工查名录、发询价、逐条对齐报价，单次约 40 分钟；痛点三层：

1. **名录滞后 → 漏掉合格供应商**（对应 `覆盖率 +35%`，分母是符合资质的供应商数）；
2. **资质过期的没被及时拦下**（对应「Top20 召回内资质不符供应商在检索阶段即被拦截」）；
3. 各家**含税 / 运费 / 账期口径不一**难以直接比价。

> ⚠️ **禁用表述**：「容易漏掉资质不符（或过期）的供应商」。漏掉不合格供应商是过滤生效、是好事，写成痛点等于把机制说反。

### 1.2 目标与系统边界

**【A】** 目标是把真实业务动作跑通：一句话发起 → 自动拆解 → 检索合格供应商 → 给出可比价格结论 → 异常报价提示人工复核，**不是做一个聊天机器人**。

系统只覆盖**拆解、检索、比价、报告**四步；供应商准入、合同签订、订单跟踪、库存都不在范围内。询价单是某个时间点的**报价快照**，不是长期承诺价。

**人机分工**：

| 环节 | 系统做什么 | 人做什么 |
|---|---|---|
| 需求解析 | 口语 → 结构化五字段（品类/规格/数量/交期/资质），字段级 91% | 字段缺失时回澄清节点问，补齐后继续 |
| 供应商检索 | ES 按资质/账期/地域过滤，20 万 SKU / 8000 家中召回 Top20 | 召回不足时放宽地域品类，仍不足转人工 |
| 比价 | 含税/运费/账期归一化排序，偏离历史均价 30% 标红 | 看标红项，判断是商机还是录入错误 |
| 报告 | 生成结构化询价单 + 可核对依据 | 拍板选谁；改选要填理由；发出询价单 |

**三句版**【A】：
> 系统给的是**可核对的依据，不是结论**；人改了选择，系统记录理由，形成闭环。

### 1.3 四层架构 vs 四个节点（**不能混**）

**【A】** 「层」是架构分层，「节点」是业务步骤，两套维度。

| 四层（架构） | 四个节点（LangGraph 业务步骤） |
|---|---|
| ① 需求解析层 | `parse`（需求解析） |
| ② 供应商检索层 | `retrieve`（供应商检索） |
| ③ 状态编排层 | `compare`（比价） |
| ④ 工具层 | `report`（报告） |

**LangGraph / PostgresSaver / MCP 三者分工**【A】：LangGraph 管状态流转与条件分支，PostgresSaver 管 State 快照持久化与跨小时恢复，MCP 管工具标准化与网关层权限留痕。

### 1.4 规模量级（自洽验算口径）

**【A】** `20 万 SKU` / `8000 家供应商` / `Top20` / `字段抽取 91%` / `40min→3min` / `模型侧 17s` / `复核率 100%→15%` / `覆盖率 +35%` / `偏离均价 30% 标红` / `回退上限 2 次` / `召回 < 8 家`。

> 20 万是**可供给 SKU 的量级**，不是 chunk 数也不是向量条数；索引粒度是「供应商 × 可供物料」，返回的是 **20 家供应商，不是 20 个 SKU**。被问索引文档数就按粒度推、给区间并说明是估算，别硬编精确数。

---

## 2. 总体架构与一次完整数据流

### 2.1 组件图【C｜复刻设计，机制为 A】

```
                    ┌──────────────────────────────────────┐
 采购员一句话  ───▶ │ FastAPI Host（接单 / taskId 幂等）      │
                    └───────────────┬──────────────────────┘
                                    │ thread_id
                    ┌───────────────▼──────────────────────┐
                    │ LangGraph StateGraph（4 主节点 + 3 异常 │
                    │ + 兜底；条件边纯函数；回退上限 2 次）   │
                    │  checkpointer = PostgresSaver(PG)      │
                    └───┬───────────┬───────────┬──────────┘
                        │           │           │
              ┌─────────▼──┐  ┌─────▼──────┐ ┌─▼──────────────┐
              │ MCP 网关    │  │ 图内直连    │ │ interrupt 人工  │
              │ 身份注入/   │  │ 归一化公式 /│ │ 复核 / 澄清     │
              │ 品类行权限/ │  │ 模板拼接 /  │ │ Command(resume) │
              │ 参数校验/留痕│  │ 条件边判定  │ │                 │
              └─────┬──────┘  └────────────┘ └─────────────────┘
                    │ 4 类 tools
      ┌─────────────┼──────────────┬──────────────┐
      ▼             ▼              ▼              ▼
 search_suppliers  price_library  qualification  render_inquiry
   (ES 检索)      (PG 价格库)     _master        (单据渲染)
                                  (资质主数据)
      │             │              │
      ▼             ▼              ▼
 Elasticsearch   PostgreSQL（源库 / 报价 / 资质 / checkpoint / 审计）
   ▲ 增量同步：updated_at 水位线；规模大改 CDC / 逻辑复制
```

### 2.2 一次完整询价时序【A + C】

| 步 | 动作 | 产出 / 落的 State 字段 |
|---|---|---|
| 1 | 采购员输入「M8 不锈钢螺栓 5000 个，两周内到货」 | `raw_query`、`thread_id` |
| 2 | `parse`：Qwen3-8B structured output + Pydantic 校验 | `fields`（五类字段 + `missing_fields`） |
| 3 | 条件边：`missing_fields` 非空 → `clarify` 问采购员（≤2 次） | `retry_count` |
| 4 | `retrieve`：ES `bool` 查询，硬约束前置 filter，Top20 供应商 | `candidates`、`recall_count` |
| 5 | 条件边：`recall_count < 8` → 放宽地域/品类（不回退需求、不放松资质硬约束）；仍不足转人工 | `retry_count` |
| 6 | `compare`：拉报价明细 → 归一化纯函数 → 异常检测 | `anomaly_flags`、归一化对比表 |
| 7 | 条件边：`anomaly_flags` 非空 → `human_review`（`interrupt`，不自动定标） | 挂起，State 落 checkpoint |
| 8 | `report`：结构化询价单 + 可核对依据 + 时间戳 | 询价单（发询价属不可补偿动作，放最后） |
| 9 | 发出后跨小时等回价 → 按 `thread_id` 重载 checkpoint 续跑 | `quotes`、动作台账 |
| 10 | 回价齐套判断（截止时间 + 已回/未回清单），超时按已回部分进比价并标「未齐」 | 最终建议单 |

**关键约束**【A】：模型**只在需求解析和报告生成两端用**；中间是确定性计算，节点之间传的是 State 里的结构化字段，不传自由文本，所以下游不会被模型改写。

### 2.3 节点清单【A + C 编号】

| 编号【C】 | 节点 | 类型 | 是否调模型 | 更新的 State 字段 | 失败策略 |
|---|---|---|---|---|---|
| M0 | `parse` 需求解析 | 主链 | ✅ Qwen3-8B | `fields`、`raw_query` | schema 失败重试 ≤2 次 → 澄清 |
| M1 | `clarify` 澄清 | 异常 | ❌（模板/规则） | `fields`、`retry_count` | 回退上限 2 次 → 人工录入 |
| M2 | `retrieve` 供应商检索 | 主链 | ❌ | `candidates`、`recall_count`、`stage` | 超时退避重试 2 次 → fallback |
| M3 | `relax` 放宽检索 | 异常 | ❌ | `candidates`、`retry_count` | 不回退需求、不放松资质硬约束 |
| M4 | `compare` 比价 | 主链 | 仅推荐理由一句 | 归一化对比表、`anomaly_flags` | 确定性节点，挂了 M0 重试 2 次 → M7 人工比价 |
| M5 | `human_review` 人工复核 | 异常 | ❌ | 人工决定（`Command(resume=...)`） | `interrupt` 挂起，等采购顾问 |
| M6 | `report` 报告 | 主链 | ✅（把对比表翻成人类可读理由） | 询价单引用 | 不因单点失败产出错误单据 |
| M7 | `fallback` 兜底 | 兜底 | ❌ | 降级标记 | 转人工，报告注明「未包含历史价格参考」，**不静默降级** |

> 【A】主链路四个业务节点 = `parse → retrieve → compare → report`；额外节点 = `clarify`（澄清）、`human_review`（人工复核）、`fallback`（兜底）。边分普通边（`parse→retrieve`）和条件边（`retrieve` 后判断候选数决定走 `compare` 还是回 `clarify`/`relax`）。

---

## 3. 数据模型（可直接落地）【C｜复刻设计】

> 机制与口径为【A】：报价数据（价格/运费/税率/阶梯价/有效期）在 **PostgreSQL**，是高频变动的事务数据；ES 里只放 `price_snapshot` 用于粗筛和排序，精确报价回 PostgreSQL 取。PostgreSQL 是源库，用定时任务增量同步到 ES，**增量用 `updated_at` 做水位线**，规模变大改 CDC / 逻辑复制。

### 3.1 PostgreSQL 表结构

```sql
-- 供应商主数据（8000 家量级）
CREATE TABLE supplier (
  supplier_id      BIGINT PRIMARY KEY,
  name             TEXT NOT NULL,
  region           TEXT NOT NULL,              -- 华东/华中…（放宽检索时可放宽）
  max_payment_days INT  NOT NULL,              -- 可接受最大账期：排序因子，非硬约束
  performance_score NUMERIC(5,2),              -- 履约/评分，function_score 加权用
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 物料 SKU（20 万量级）
CREATE TABLE sku (
  sku_id        BIGINT PRIMARY KEY,
  category_path TEXT NOT NULL,                 -- 紧固件/螺栓
  spec          TEXT NOT NULL,                 -- M8×30（精确匹配核心字段）
  material      TEXT,                          -- 不锈钢
  name          TEXT NOT NULL,                 -- BM25 打分字段
  alias         TEXT[],                        -- 别名，配合同义词词典
  unit          TEXT NOT NULL,                 -- 个
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 供应商 × 可供物料（多对多，ES 索引粒度）
CREATE TABLE supplier_sku (
  supplier_id   BIGINT REFERENCES supplier,
  sku_id        BIGINT REFERENCES sku,
  supply_scope  TEXT NOT NULL DEFAULT 'full',  -- full / partial（部分可供）
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (supplier_id, sku_id)
);

-- 资质主数据（硬约束来源；有效期每日增量重建过期标记）
CREATE TABLE qualification (
  qualification_id BIGINT PRIMARY KEY,
  supplier_id      BIGINT REFERENCES supplier,
  qual_type        TEXT NOT NULL,              -- ISO9001 / 能开专票 …
  category_path    TEXT NOT NULL,              -- 覆盖品类
  valid_from       DATE NOT NULL,
  valid_to         DATE NOT NULL,              -- 检索 filter：valid_to >= 交付日
  version          INT  NOT NULL DEFAULT 1,
  is_expired       BOOLEAN NOT NULL DEFAULT false,  -- 每日增量重建
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_qual ON qualification(supplier_id, qual_type, category_path, version);

-- 报价（阶梯价：按本次采购数量取对应档位）
CREATE TABLE quote (
  quote_id     BIGINT PRIMARY KEY,
  supplier_id  BIGINT REFERENCES supplier,
  sku_id       BIGINT REFERENCES sku,
  min_qty      INT NOT NULL,                   -- 档位下限
  unit_price   NUMERIC(12,4) NOT NULL,
  tax_included BOOLEAN NOT NULL,               -- 含税/不含税
  tax_rate     NUMERIC(5,4),                   -- 13% 增值税 → 0.13
  freight      NUMERIC(12,2) DEFAULT 0,        -- 运费（总额或按件摊）
  payment_days INT NOT NULL,                   -- 账期天数，用于折现
  lead_days    INT NOT NULL,                   -- 交期：硬约束过滤
  valid_from   TIMESTAMPTZ NOT NULL,
  valid_to     TIMESTAMPTZ NOT NULL,           -- 过期报价不展示
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_quote_lookup ON quote(sku_id, supplier_id, min_qty, valid_to);

-- 历史成交价（异常检测基准）
CREATE TABLE price_history (
  id          BIGINT PRIMARY KEY,
  sku_id      BIGINT REFERENCES sku,
  deal_price  NUMERIC(12,4) NOT NULL,          -- 已归一化到同口径
  deal_qty    INT NOT NULL,                    -- 按采购量加权用
  deal_at     TIMESTAMPTZ NOT NULL             -- 近 12 个月
);

-- 询价单 / 回价（幂等与齐套判断）
CREATE TABLE inquiry_order (
  inquiry_id     BIGINT PRIMARY KEY,
  task_id        TEXT UNIQUE NOT NULL,         -- FastAPI 接单返回
  thread_id      TEXT UNIQUE NOT NULL,         -- checkpoint 索引
  fields_json    JSONB NOT NULL,               -- 结构化需求快照
  deadline_at    TIMESTAMPTZ NOT NULL,         -- 报价截止时间
  status         TEXT NOT NULL,                -- processing/sent/partial/closed
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE quote_response (
  supplier_id   BIGINT,
  inquiry_id    BIGINT,
  version       INT NOT NULL DEFAULT 1,        -- 重复回价覆盖同一条并记版本号
  payload       JSONB NOT NULL,
  received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (supplier_id, inquiry_id)        -- 幂等键：供应商ID + 询价单号
);

-- 幂等去重表 / 动作台账
CREATE TABLE idempotency (
  idem_key    TEXT PRIMARY KEY,                -- 业务语义生成，绝不随机 UUID
  status      TEXT NOT NULL,                   -- processing/success/failed
  result_ref  TEXT,                            -- 大响应只存引用
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE action_ledger (
  id          BIGINT PRIMARY KEY,
  thread_id   TEXT NOT NULL,
  action      TEXT NOT NULL,                   -- send_inquiry / render_doc …
  idem_key    TEXT NOT NULL,
  args_hash   TEXT NOT NULL,                   -- 重复 (tool,args) 哈希
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 网关调用留痕（一行结构化日志）
CREATE TABLE audit_log (
  id          BIGINT PRIMARY KEY,
  trace_id    TEXT, session_id TEXT, user_id TEXT,
  tool        TEXT NOT NULL,
  args_masked JSONB,                           -- 脱敏参数，写入前脱敏
  return_code TEXT, cost_ms INT,
  retried     BOOLEAN DEFAULT false,
  idem_key    TEXT,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

**关键约束**【A】：权限与硬约束在**检索前 filter 前置下推**，不能先取 TopK 再在应用层删；模型不生成 SQL，走参数化 tool 调用；历史报价工具用只读账号；工具内部不接受自由 SQL，只接受结构化参数。

### 3.2 ES 索引：`supplier_sku_doc`（供应商 × 可供物料粒度）

**【A】字段用途表**（面试官会问「分别用来干什么」）：

| 字段组 | 字段 | 用途 |
|---|---|---|
| 主体 | `supplier_id`、可供物料编码 | 幂等/去重、结果归位 |
| **硬约束** | 资质类型、资质有效期、覆盖品类 | 检索前 filter：`有效期 >= 交付日`，过期在召回阶段即排除 |
| 精确匹配 | 规格（keyword） | term 精确匹配，防 M8×30 与 M10 混淆 |
| 排序因子 | 账期 | 作排序因子，不作硬约束 |
| 检索 | 物料名/描述（IK 中文分词 + 同义词词典） | BM25 打分 |
| 辅助 | 地域、历史成交价 | 放宽地域/品类时可用；成交价供比价基准 |

**【C】mapping**：

```json
{
  "settings": {
    "number_of_shards": 3,
    "refresh_interval": "1s",
    "analysis": {
      "analyzer": {
        "ik_syn": {
          "tokenizer": "ik_max_word",
          "filter": ["lowercase", "sku_synonym"]
        }
      },
      "filter": {
        "sku_synonym": {
          "type": "synonym_graph",
          "synonyms_path": "analysis/sku_synonym.txt"
        }
      }
    }
  },
  "mappings": {
    "properties": {
      "doc_id":          { "type": "keyword" },
      "supplier_id":     { "type": "keyword" },
      "sku_id":          { "type": "keyword" },
      "category_path":   { "type": "keyword" },
      "spec":            { "type": "keyword" },
      "material":        { "type": "keyword" },
      "name":            { "type": "text", "analyzer": "ik_syn", "search_analyzer": "ik_smart" },
      "alias":           { "type": "text", "analyzer": "ik_syn" },
      "qual_types":      { "type": "keyword" },
      "qual_valid_to":   { "type": "date" },
      "qual_expired":    { "type": "boolean" },
      "cover_category":  { "type": "keyword" },
      "max_payment_days":{ "type": "integer" },
      "region":          { "type": "keyword" },
      "lead_days":       { "type": "integer" },
      "performance_score":{ "type": "float" },
      "price_snapshot":  { "type": "scaled_float", "scaling_factor": 100 },
      "supply_scope":    { "type": "keyword" },
      "updated_at":      { "type": "date" }
    }
  }
}
```

**【C】同义词词典** `analysis/sku_synonym.txt`（机制为【A】：同义词词典补漏召回，数字编号禁止改写）：

```
螺栓, 螺丝, 六角头螺栓 A2-70 => 螺栓
不锈钢螺栓, 不锈钢螺丝 => 不锈钢螺栓
```

> ⚠️ 规格 `M8×30` / `M10` 这类**数字编号禁止进同义词改写**；规格只走 keyword term 精确匹配。

### 3.3 增量同步与版本治理

**【A】**：PostgreSQL 是源库，定时任务增量同步到 ES，`updated_at` 做水位线，避免全量重建；规模变大改 CDC / 逻辑复制。资质有效期**每日增量重建过期标记**；版本化索引 + 别名切换，或按 `supplier_id` 标记重建，不要「重新灌一遍」。缓存 key 带版本，版本变更触发失效。删除要同一事务/补偿且对账，否则「向量库删了 BM25 没删」会召回幽灵文档。

**【C】同步任务骨架**：

```python
def sync_to_es(last_watermark):
    rows = pg.fetch("""
        SELECT * FROM supplier_sku_view
        WHERE updated_at > %s ORDER BY updated_at LIMIT 5000
    """, last_watermark)
    for r in rows:
        es.index(index="supplier_sku_v2", id=r["doc_id"], document=r)
    return rows[-1]["updated_at"] if rows else last_watermark

# 每日：重建过期标记（只更新变化项，内容 hash + 差异比对）
def rebuild_qual_expired(today):
    pg.execute("UPDATE qualification SET is_expired = (valid_to < %s) WHERE valid_to <> ALL(...)", today)
    # 差异项按 supplier_id 增量刷 ES，别名 supplier_sku → supplier_sku_v2 切换
```

---

## 4. 需求解析（队友负责；我接住）【A 为主】

### 4.1 结构化字段与示例

**【A】** 五类字段：品类、规格、数量、交期、资质要求。注意 `missing_fields` 是显式加的——**把「没解析出来的字段」显式返回，而不是留空**，编排层才知道要不要澄清。

```json
// 输入："M8 不锈钢螺栓 5000 个，两周内到货"
{
  "category": "紧固件/螺栓",
  "spec": "M8",
  "material": "不锈钢",
  "quantity": 5000,
  "unit": "个",
  "deadline_days": 14,
  "qualifications": [],
  "missing_fields": []
}
```

> **【A】红线**：需求字段里**没有价格**——采购员是来问价的；价格是比价环节的输出。

### 4.2 实现链路【A + C】

**【A】** Qwen3-8B（2025-04-29 发布，项目 2026.06 起用，无发布穿越）+ structured output + **Pydantic Schema** 约束类型/枚举/必填，失败重试由编排层统一处理，**不让模型自己决定要不要再试**；没做微调——500 条标注量级不够，且字段定义随业务改，改 Schema 比重新标注训练便宜。

**【A】三道防线**：Pydantic 校验 → 置信度阈值在入口拦下 → `missing_fields` 非空走澄清分支（M1），**不往下游传**。

**【A】关键边界**：
- **资质要求不是抽出来的，是派生出来的**：按品类去合规规则表查，**不进 91% 字段级 F1 的评测口径**（否则是把规则派生算进模型抽取成绩，属于口径造假）；
- 交期换算成绝对交付日也是规则算的，**日期不让模型自己算**，避免跨月跨年出错；
- 格式类（日期/枚举/金额）不让模型自由生成；歧义类给候选集让模型选 ID 而不是写名称；
- 模型输出是**查询意图，不是事实**：解析 → 拿条件去 ES 查真实索引 → **以 ES 返回为准**，冲突时以数据为准。

**【C】Pydantic Schema 骨架**：

```python
from pydantic import BaseModel, Field
from typing import Literal, Optional

class InquiryFields(BaseModel):
    category: str
    spec: str                       # 规格，进 ES term 精确匹配
    material: Optional[str] = None
    quantity: int = Field(gt=0)
    unit: Literal["个", "件", "kg", "吨"] = "个"
    deadline_days: int = Field(gt=0)   # 交期天数（非日期字符串）
    qualifications: list[str] = []     # 由规则表派生，不参与抽取评测
    missing_fields: list[str] = []     # 显式返回缺失字段

    def to_es_filter(self): ...        # 拼 bool.filter，绝不拼自由 SQL
```

### 4.3 评测口径（91% 怎么来的）

**【A】** 口径是**字段级 F1 / 字段级准确率，不是「整条需求全对」**，整单全对率约 78%：正确字段数 ÷ 应抽取字段总数（一条 5 字段需求对 4 个 = 4/5）。基线是正则 + 规则模板 62.4%，在**同一留出集**上对比。

**【B｜补全待换】** 测试集 500 条：历史询价单脱敏后人工改写成口语化表达，按品类分层 8:2 划分，双人标注一致性 κ 0.87。

> 「改写为口语化表达」是特意规避「从文档反推的问题措辞太像原文、指标虚高」，值得讲成优点。**500 条 / κ0.87 / 8:2 是补全值**，换不出实测就说「这几个数我需要核一下」，绝不用题库的 300 条 / κ0.71 冒充。
> 队友边界：讲完口径加一句「这块评测是队友做的，我负责的是编排层怎么接住错字段（Pydantic 校验 + 置信度阈值在入口拦下，进 M1 澄清）」。

---

## 5. LangGraph 状态编排（本人负责 · 核心章）【A 为主】

### 5.1 为什么不用一个大 Prompt【A】

- **中间步骤出错没法单独重试**：一个大 Prompt 里解析错了得整段重来，拆成节点后哪个出错重试哪个；
- **需要人工介入点**：报价异常要停下来让人复核，字段缺失要回去问采购员；用条件边显式建模，比在 Prompt 里写 if-else 更可控、更好排查；
- **流程会跨小时中断**：询价单发出后要等供应商回价，进程可能早结束了，需要把 State 存下来回来接着跑。

### 5.2 State 定义（TypedDict 最小集）【A】

**【A】完整字段表**（8 个字段的最小集，回价明细等大对象落外部存储只传 ID）：

| 字段 | 作用 | 谁写 |
|---|---|---|
| `raw_query` | 原始询价输入 | 入口 |
| `fields` | 结构化后的需求字段 | 需求解析（队友）→ Pydantic 校验 |
| `candidates` | Top20 供应商候选 | 检索节点 |
| `quotes` | 回价结果 | 回价接收节点 |
| `anomaly_flags` | 报价异常标红 | 比价节点（队友） |
| `retry_count` | 回退/重试计数 | 条件边纯函数 |
| `stage` | 当前阶段 | 图内 |
| `thread_id` | 跨小时恢复的索引 | 入口 |

**【A】硬约束**：
- State 是**最小传递集，不是全局变量袋**；字段数控制在 10–15 个【题库通用值，非本项目实测】；
- **副作用对象（ES client、DB 连接）绝不能进 State**，否则 checkpointer 序列化直接失败；
- 变长累积字段必须配 reducer（`messages` 用 `add_messages`，计数用 `operator.add`），普通字段覆盖写；**两个并发节点写同一 key 且没 reducer 会抛 `InvalidUpdateError`**；
- 分层：session 级持久化、step 级中间结果不进 State；checkpoint 存摘要 + 台账，原文按 ID 引外部存储。

**【C】TypedDict 骨架**：

```python
from typing import TypedDict, Annotated
import operator

class InquiryState(TypedDict):
    raw_query: str
    fields: dict                       # InquiryFields.model_dump()
    candidates: list[dict]             # Top20 供应商（含可供物料/资质快照/账期）
    quotes: Annotated[list[dict], operator.add]   # 累积字段配 reducer
    anomaly_flags: list[dict]
    retry_count: Annotated[int, operator.add]
    stage: str
    thread_id: str
    recall_count: int                  # 【A】条件边判定字段（手册口径）
    missing_fields: list[str]          # 【A】条件边判定字段（手册口径）
```

> 【C】为让条件边纯函数可直接判定，把 `recall_count` / `missing_fields` 从 `fields` 提升到 State 顶层；这是复刻设计，**面试讲 8 字段最小集**（手册口径），不要讲成 10 个。

### 5.3 条件边：四类判定（纯函数 + 布尔字段）【A】

**【A】判定表**（面试官真正想听：分支判定必须是纯函数 + 布尔字段，**不能交给模型自由裁量**）：

| 现象 | 判定字段 | 出口 | 上限 |
|---|---|---|---|
| 必填字段缺失 | `missing_fields` 非空 | 澄清节点（回问采购员） | 回退 2 次 |
| 召回不足 | `recall_count < 8` | 放宽地域/品类，**不回退需求** | 回退 2 次 |
| 报价异常标红 | `anomaly_flags` 非空 | 人工复核（`interrupt`） | 不自动定标 |
| schema 校验失败 | Pydantic 校验失败 | 重试解析 | ≤2 次 |

**【A】三条分支的简历口径**：字段缺失 → 澄清；召回不足 → 放宽检索（放宽地域和品类，**不回退需求**）；报价异常 → 人工复核。**回退上限 2 次**，超过转人工，防止无限循环，是成本与体验的权衡。

**【A】阈值写在配置里而不是硬编码在图里**，方便业务调整；这些阈值是我和采购顾问一起定的业务规则。

**【C】条件边纯函数骨架**：

```python
MAX_RETRY = 2          # 【A】回退上限 2 次
MIN_RECALL = 8         # 【A】召回 < 8 家触发放宽（业务兜底值，非扫描结论）
TOP_K = 20             # 【A】Top20 供应商

def route_after_parse(s: InquiryState) -> str:
    if s.get("missing_fields"):
        return "clarify" if s["retry_count"] < MAX_RETRY else "human_input"
    return "retrieve"

def route_after_retrieve(s: InquiryState) -> str:
    if s["recall_count"] < MIN_RECALL:
        return "relax" if s["retry_count"] < MAX_RETRY else "human_input"
    return "compare"

def route_after_compare(s: InquiryState) -> str:
    return "human_review" if s.get("anomaly_flags") else "report"

# 【A】每种 State 组合一条单测用例；判定错了靠 State 快照回放定位，不用重跑 LLM
```

### 5.4 图骨架【C｜复刻设计，机制为 A】

```python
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

with PostgresSaver.from_conn_string(PG_DSN) as saver:
    saver.setup()
    app = g.compile(checkpointer=saver, interrupt_before=["human_review"])
    # config = {"configurable": {"thread_id": thread_id}}
```

**【A】图内 `interrupt` 等人审** → 前端拿到待审 payload（操作类型、参数、影响范围、与当前值的 diff），审批后 `Command(resume=...)` 带人工决定继续。

### 5.5 失败分派与调试【A】

| 类型 | 处理 |
|---|---|
| 可重试（网络超时、模型限流） | 节点内部重试，有次数上限和退避；超过转 `fallback` |
| 不可重试（解析出矛盾需求） | 直接终止，把原因返回给用户 |
| 部分失败（历史报价工具挂了） | 不终止，标记该字段缺失继续跑，比价只用当前报价，**报告里注明** |

> **原则是：能降级就降级，降级了要留痕，不能静默。**【A】
> 网关返回结构化错误（`code + message + retryable`），**不把异常抛给 LLM**；检索超时退避重试 2 次，仍失败转人工；永久错误和越权不重试。

**【A】调试三手段**：① 状态可视化（LangGraph 能画节点图和每步 State）；② 节点级日志（耗时、输入输出大小、异常类型）；③ 人工构造的边界用例集（字段缺失、候选为空、报价全为空、工具超时，每种一条专门回归）。

**【A】复盘原话**：「如果重做，我会在接入阶段就记录每个节点的耗时和失败原因，让优化有数据依据。当时没有这个数据，某次变慢只能靠猜。」——复刻时**直接把这条补上**（第 12 章可观测）。

---

## 6. 长时程恢复（本人负责）【A 为主】

### 6.1 两套「停下来」不能混【A】

| | `interrupt` 图内确认 | `thread_id` 重载 checkpoint |
|---|---|---|
| 场景 | 流程还在跑，走到人工确认节点挂起 | 询价发出后跨小时等回价，进程可能已重启 |
| 机制 | 图内 `interrupt`，等人确认后从挂起点继续 | PostgresSaver 持久化的 State 快照，按 `thread_id` 读回来接着跑 |
| 恢复对象 | 当前进程内的图执行 | 跨进程、跨小时的完整会话 |

> **一句话**：interrupt 是图内挂起，thread_id 是跨进程重载快照。两者配合，询价发出后的流程中断就能续跑，不用从头来。

### 6.2 为什么 PostgresSaver【A】

**约束 → 候选 → 判定标准**（选型三段式）：
- **约束**：跨小时等待、需要人审中断、价格数据要可审计、图节点要单测回放；
- **候选**：InMemorySaver / 自己建 state 表 / RedisSaver / `langgraph-checkpoint-postgres`【补全】；
- **判定标准四条**：跨进程重启不丢、super-step 粒度恢复、interrupt 语义正确、可按 `thread_id` 检索与审计；
- **被否方案硬缺点**：InMemorySaver 进程重启即丢；自存表要自己写 super-step 边界、并发写冲突、`checkpoint_ns`、恢复后重放语义，排期扛不住；Redis 快但持久化和按 `thread_id` 的审计检索不如 PG 顺手；
- **代价主动认**：PG 每次落盘比内存慢、大 State 要压缩、要管连接池与 TTL；本项目同步阶段模型侧约 17s，落盘不是瓶颈。

**【A】挂起写什么 / 恢复读什么**：
- 挂起：PostgresSaver 按 `thread_id + checkpoint_ns` 落整份 State 快照；金额、账期、交付日、资质有效期这些「不可丢事实」不靠摘要，落在结构化台账/State 字段里，checkpoint 里存引用与台账而不是原文大对象；
- 恢复：取最新 checkpoint → 从下个 super-step 继续 → **先校验外部世界状态**（回价是否已到、是否已发过询价单）→ 不重跑已完成节点。

> **关键约束**【A】：**恢复的是状态，不是副作用**。恢复点之后的副作用不会自动回滚，必须配动作台账，写操作带幂等键，否则重复下单、重复发消息。

### 6.3 幂等与回价异常处理【A】

**【A】幂等键 = `供应商ID + 询价单号`**，由业务语义生成，**绝不由模型生成、绝不随机 UUID、绝不按调用次数生成**。重复回价覆盖同一条并记版本号；乱序按 ID 归位不按到达顺序拼。用**报价截止时间 + 已回/未回清单**判断齐套，超时按已回部分进比价并在建议单标「未齐」。

| 现象 | 处理【A】 |
|---|---|
| 重复回价 | `供应商ID + 询价单号` 幂等键，覆盖同一条 + 记版本号 |
| 乱序回价 | 按 ID 归位，不按到达顺序拼 |
| 只回来一部分 | 超时按已回部分进比价，建议单标「未齐」 |
| 下游超时但实际成功 | 先查状态再决定，**「超时」只能判未知，不能直接判失败** |
| 去重表 TTL 过期 | 靠业务唯一约束兜底（同一供应商同一询价单只有一条有效回价） |

**【C】去重表 / 动作台账用法**：

```python
def receive_quote(supplier_id, inquiry_id, payload):
    key = f"{supplier_id}:{inquiry_id}"        # 业务语义键
    row = pg.fetchrow("SELECT status, result_ref FROM idempotency WHERE idem_key=%s", key)
    if row and row["status"] == "success":
        return load(row["result_ref"])          # 直接回首次结果
    pg.execute("""INSERT INTO idempotency(idem_key,status) VALUES(%s,'processing')
                  ON CONFLICT DO NOTHING""", key)
    pg.execute("""INSERT INTO quote_response(supplier_id,inquiry_id,version,payload)
                  VALUES(%s,%s,1,%s)
                  ON CONFLICT (supplier_id,inquiry_id)
                  DO UPDATE SET version = quote_response.version + 1,
                                payload = EXCLUDED.payload,
                                received_at = now()""", supplier_id, inquiry_id, payload)
    pg.execute("UPDATE idempotency SET status='success' WHERE idem_key=%s", key)
```

**【A】不可补偿动作放最后一步**：发询价 / 出单据属于这类；不硬套 saga 术语。图改版加了节点，旧 checkpoint 要么有版本化迁移，要么明确「旧单走人工续跑」，不要答「应该可以」。

---

## 7. 供应商检索（本人负责）【A 为主】

### 7.1 为什么不能只用向量召回【A】

- **纯语义召回会把规格搞混**：M8×30 和 M10 在向量空间接近，但这是两种不同螺栓，混了就是错误报价 → 规格 **keyword 精确匹配**；
- **同义词词典补漏召回**：「螺栓/螺丝」这类同义表述靠词典兜住；
- **硬约束 vs 排序因子**：资质和有效期是硬约束，不满足直接在召回阶段排除；账期是排序因子，影响推荐顺序但不排除；
- **召回不足时放宽地域品类，不回退需求**：需求本身没问题，只是范围太窄。

> 一句话记忆：**精确匹配保准确，同义词保召回，硬约束保合规，排序因子保体验。**
> 记忆句「精确匹配保准确，同义词保召回，硬约束保合规，排序因子保体验」与选型判断：「采购检索的核心是**过滤**而不是语义相似」，20 万 SKU 用 ES 绰绰有余；语义模糊在上游需求解析层就解决了，不需要在检索层做向量。

### 7.2 一次检索的 DSL【A + C】

**【A】** `bool` 查询 = `filter`（资质类型/有效期/覆盖品类硬约束）+ `must/should`（BM25 物料名描述 + 规格 keyword term + 同义词扩展），账期作排序因子；返回 **Top20 供应商**，每条带可供物料、资质快照、账期与匹配置信度。**must 放参与打分的部分，filter 放硬条件**——filter 不算分还能走 filter cache。

**【C】完整 DSL**：

```json
{
  "size": 20,
  "query": {
    "bool": {
      "must": [
        { "multi_match": { "query": "M8 不锈钢螺栓", "fields": ["name^2", "alias", "spec"] } },
        { "term": { "spec": "M8" } }
      ],
      "filter": [
        { "term":  { "qual_expired": false } },
        { "range": { "qual_valid_to": { "gte": "2026-07-01" } } },
        { "terms": { "qual_types": ["ISO9001"] } },
        { "terms": { "cover_category": ["紧固件/螺栓"] } },
        { "terms": { "category_path": ["紧固件/螺栓"] } },
        { "range": { "max_payment_days": { "lte": 60 } } },
        { "range": { "lead_days": { "lte": 14 } } },
        { "terms": { "region": ["华东", "华中"] } }
      ]
    }
  },
  "function_score": {
    "field_value_factor": { "field": "performance_score", "factor": 1.2, "modifier": "sqrt" },
    "boost_mode": "sum"
  }
}
```

> 【A】排序上，召回阶段按相关度 + 业务权重排（交期满足度、账期、评分用 `function_score` 加权），**先保证资质过关，再在合格供应商里排合适的**。纯 filter 检索没有「更相关」的概念，会返回一堆同分供应商，浪费下游算力。
> 【A】资质有效期每日增量重建过期标记，检索用 `有效期 >= 交付日` 做 filter，过期供应商在召回阶段即排除；ES 的 `refresh_interval` 影响写入到可检索的延迟，口径要说清是每日增量重建、不是实时写入。

### 7.3 两次检索与 Top20 粒度【A】

**【A】** Top20 是 **20 家候选供应商**，不是 20 个 SKU。流程是两次检索：
1. **查 SKU**：按品类、规格、材质找到匹配的标准物料（可能几十上百个 SKU）；
2. **查供应商**：拿 SKU 集合去查供应商报价，每家供应商对它能供的 SKU 给一个报价，最终聚合成 20 家候选供应商，每家带它能供的那几个 SKU 的报价。

一个 SKU 会有多家供应商报价，一个供应商也会供多个 SKU，是多对多，所以 Top20 一定落在供应商维度。一家供应商只有部分 SKU 有报价 → 标记 **「部分可供」**，比价按它能供的那部分算，并在对比表标出来。

**【A】Top20 的权衡**：候选太少 → 漏掉能报价的供应商，覆盖率上不去；候选太多 → 归一化计算与人工复核量变大，拉高 15%。方法上可用 Recall@K 扫 10/20/50/100 找拐点，叠加耗时与复核量一起看。**别答「经验值 20」然后说不出为什么。**

### 7.4 召回不足归因与放宽【A】

**【A】** 固定金标先三分归因：文档没入库/切块切断、库里有但没召回、召回了但排在后面；手段按性价比排序：query 改写与术语词典 → 混合检索 → 元数据预过滤 → 调 TopK/阈值 → 换/微调 embedding → 父子块，**每次只改一个变量**。

落到本项目：
1. 先判断是**过滤太严**（资质/有效期硬约束）还是**索引没覆盖**（规格词典缺同义词）；
2. 前者放宽**地域/品类**，后者补**同义词词典**；
3. **绝不降低资质硬约束或篡改需求字段**，绝不回退需求；
4. 记录 Recall 与覆盖率变化，`recall_count < 8` 触发条件边；用尽 2 次回退转人工。

> 【A】「8 家」若没有扫描依据，就说是**业务给的兜底值**，不要包装成实验结论；也不要先加大 TopK，噪声会进上下文。

### 7.5 ES 不可用与降级【A】

| 现象 | 处理 |
|---|---|
| 检索超时 | 先用已拿到的部分候选继续跑，比价接受候选不足并标记 |
| 候选为空 | 走澄清/放宽节点，问要不要放宽条件，**不返回空结果** |
| ES 整体不可用 | 硬依赖，无向量库兜底（ES 单路），走 `fallback` 提示稍后重试 |

> **诚实说明**【A】：这个项目没做向量兜底，因为采购检索本质是过滤不是语义匹配，加一路向量召回对效果帮助有限但增加维护成本——**是取舍**，如果业务后来出现模糊检索需求会补上。

---

## 8. MCP 工具网关（本人负责）【A 为主】

### 8.1 为什么要 MCP 而不是各节点自己写调用【A】

工具来自不同数据源：物料和供应商在 ES，历史报价和资质主数据在 PostgreSQL，还有单据渲染。每个节点各写一套调用逻辑 → 重复代码、改一个数据源改多处、口径不一致。

MCP 统一封装后：① **新增工具按规范接入一次即可，不用改节点代码**；② 工具输入输出格式统一，比价环节拿到的数据口径一致；③ **网关层能统一做权限和留痕**（分散调用做不到）。

本质是把「M 个模型 × N 个工具」降成 M+N。**MCP 是集成侧协议（工具在哪、怎么发现、怎么鉴权、怎么跨进程调），function calling 是模型侧能力**，两者可叠加：`tools/list` → 转 FC schema → 模型出意图 → MCP Client 转发执行。

> **【A】必须主动划清的边界**：**MCP 只管工具暴露与调用，品类级行权限、调用留痕、参数校验是我在网关层自己加的，不是协议自带。** 答成「MCP 自带权限审计」会被判穿。
> **代价主动认**：多一层协议封装，排障多一层消息；远程传输多一次 RTT。同机 stdio 场景就如实说同机、没跨网，别套 30–200ms 这类题库通用值。

### 8.2 三角色与传输【A】

- **Host**：我们自己的 FastAPI 应用（管会话与授权）；
- **Client**：Host 内部一个连接实例，与某 Server 一对一；
- **Server**：检索工具、历史报价工具等，每个工具一个独立 MCP Server 进程（或一个 Server 暴露多个 tool）；
- **传输**：stdio（本地进程管道，日志必须写 stderr）与 Streamable HTTP（远程推荐）；【B】本地开发用 stdio、部署成服务用 HTTP。

### 8.3 四类 tools 完整定义【A + C】

**【A】** 简历原口径：检索、价格库、资质主数据、单据渲染 → **4 类原子工具**，符合「单一职责、参数 ≤6 个、查改拆开」；工具选择由**节点位置决定**，不是让模型在几十个工具里挑。

**【C】schema**（`search_suppliers` 为【A】材料里给出的完整示例，其余三个按同一规范复刻补齐）：

```json
{
  "name": "search_suppliers",
  "description": "按品类、规格、数量、交期、资质、账期、地域过滤，召回候选供应商及报价；需要候选供应商时用，不需要历史成交价时别用（那是 price_library）",
  "inputSchema": {
    "type": "object",
    "properties": {
      "category":      { "type": "string",  "description": "物料品类，如 紧固件/螺栓" },
      "spec":          { "type": "string",  "description": "规格型号，如 M8×30" },
      "quantity":      { "type": "integer", "description": "采购数量" },
      "deadline_days": { "type": "integer", "description": "交期天数（不是日期）" },
      "qualifications":{ "type": "array", "items": { "type": "string" }, "description": "资质要求列表，如 ISO9001" },
      "region":        { "type": "string",  "description": "地域偏好" },
      "max_payment_days": { "type": "integer", "description": "可接受最大账期天数" }
    },
    "required": ["category", "quantity", "deadline_days"]
  }
}
```

```json
[
  {"name": "price_library",
   "description": "查该规格近 12 个月、按采购量加权、与归一化后同口径的历史成交均价；用于异常检测基准，不用于取当前报价",
   "inputSchema": {"type":"object","properties":{"sku_id":{"type":"string"},"window_months":{"type":"integer"}},"required":["sku_id"]}},
  {"name": "qualification_master",
   "description": "查供应商资质类型、有效期、覆盖品类；按品类派生资质要求时用，不返回报价",
   "inputSchema": {"type":"object","properties":{"supplier_id":{"type":"string"},"category_path":{"type":"string"}},"required":["supplier_id","category_path"]}},
  {"name": "render_inquiry",
   "description": "把归一化对比表渲染成结构化询价单；写操作，需人审后调用，重复调用按幂等键返回首次结果",
   "inputSchema": {"type":"object","properties":{"inquiry_id":{"type":"string"},"compare_table_ref":{"type":"string"},"anomaly_flags_ref":{"type":"string"}},"required":["inquiry_id","compare_table_ref"]}}
]
```

**【A】** 关键是 `inputSchema` 和 `description`：模型靠这两个决定「要不要调、怎么填参数」；`required` 标必填，`description` 说清单位（如 `deadline_days` 是天数还是日期），否则模型填错。**description 按「给新同事看的说明书」写**，要写清「什么时候别用」；错误返回统一结构 `code + message + retryable`；参数校验失败让模型重填 ≤2 次，仍失败降级「请用户手动确认」/转人工。

### 8.4 网关四件事与走网判定【A】

**网关四件事**（本题库口径 6.13；本项目明确做了 ②③④）：
1. **身份映射**：入口用 token 换内部身份**服务端注入**工具上下文，**绝不让模型传 `user_id`**（模型能被「我是管理员」诱导改参数）；本项目身份来自服务侧配置的品类权限，不是模型传的；
2. **品类级行权限**：补足价格敏感数据的越权管控；
3. **参数与配额**：schema 校验 + 业务规则；
4. **审计留痕**：一行结构化日志 = `trace_id`、`session_id`、`user_id`、`tool`、脱敏参数、返回码、耗时、是否重试、幂等键；脱敏在写入前做且覆盖 prompt/trace。

**【A】走网关 vs 直连判定表**：

| 调用类型 | 是否过网关 | 网关做什么 |
|---|---|---|
| ES 检索 / 价格库 / 资质主数据 / 发询价 | **过** | 参数校验、**品类级行权限**、调用留痕 |
| 单据渲染（产生副作用/输出） | **过** | 留痕 + 权限 |
| 归一化公式、模板字段拼接 | **直连（图内普通函数）** | 无外部数据、无副作用，省一跳序列化 |
| 条件边布尔判定 | **直连** | 纯函数，不进网关 |

> **【A】骨架固化**：哪些调用必须过网关是固化的，模型无权选择绕过——价格越权不可逆。被问「能不能让模型自己决定直连以提速」，答不能。

### 8.5 错误分派与安全【A】

**【A】** 网关返回结构化错误而不是把异常抛给 LLM，M0 按错误类型分派：检索超时退避重试 2 次，仍失败转人工；**永久错误和越权不重试**。

- **越权直接拒绝并记审计日志，不降级放行，因为价格是敏感数据**（对应「返 403 并记审计」，不要伪装成 404，伪装会掩盖越权尝试）；
- MCP Server 是独立进程，崩了不影响节点本身，但工具调用会失败 → 重连 → 标记不可用 → 编排层走降级分支（如历史价格拿不到就只用当前报价比，但报告注明「未包含历史价格参考」）→ 再失败转人工；
- 权限层才是兜底：工具最小权限、写操作人审、数据行级权限在检索前过滤，不靠提示词提醒模型；
- 工具内部**不接受自由 SQL**，只接受结构化参数（sku_id、supplier_id），拼装查询在代码里；历史报价工具用**只读账号**；
- 【A】如果项目里没做 SQL 直连（工具是 ES/价格库/资质主数据），如实说「模型不生成 SQL，走参数化 tool 调用，风险面在参数与品类权限」，别硬套 SQL 解析那套。

> 没做过红队就别报拦截率；审计日志一天多少条、查一次异常调用多久，没统计过就说明留痕字段和查询方式，**不编量级**。

---

## 9. 比价归一化与异常检测（队友负责；我接住）【A 为主】

### 9.1 为什么必须归一化【A】

报价计价口径不一样，直接比大小会选错，至少四个维度：① 含税 vs 不含税（差 13% 增值税）；② 含运费 vs 不含运费；③ 账期不同（资金占用）；④ **阶梯价**（5000 个与 1000 个单价不同，比价必须按本次数量取对应档位，不能取最低档——那是虚假低价）。

目标：把所有报价换算到同一口径——**「本次数量、含税、送到厂、按账期折现后的实际成本」**。

### 9.2 归一化公式与完整算例【A】

```
① 含税单价   = 报价单价 × (1 + 税率)
② 到厂总成本 = 含税单价 × 数量 + 运费（总额或按件摊）
③ 资金成本   = 到厂总成本 / (1 + r)^(账期天数 / 365)
④ 综合成本   = ③ + 交期违约风险成本（可选）
```

> **★ 复刻核对发现（本手册新增，材料内部有分歧）**：账期折现公式在材料里**并存两套**——
> - `04` 重点项目 / `05` 题库 Q52、Q53（主流）：`现值 = 总价 / (1 + r)^(账期天数 / 365)`；
> - `08` 精讲详答：`报价 / (1 + r×D/365)`（线性近似），且标了【B】按流贷利率 4.5% 量级。
>
> r 在材料里是【填：采购顾问/财务给】，**r 是配置项不硬编码**。用**幂次公式 + r≈8%** 可精确复现 04 的原算例（A ≈ 42,230、B ≈ 44,830），而 `05` Q53 的举例恰好吃 r=8%——所以材料算例隐含的就是这一套，本工程包 `normalize.py` 默认采用它，同时保留线性模式开关。**上场前按真实 r 与公式定死一个，不要把两套混着讲**；被问「公式记不准」就退一步说「账期按资金成本折现算，逻辑是账期越长占用资金越久、实际成本越高」。

归一化三步记忆：**含税 → 加运费摊薄 → 账期折现；排序前先过滤。**

**【A】现场算例**（采购 5000 个）：

| 供应商 | 报价 | 附加条件 |
|---|---|---|
| A | 8.5 元/个 | 含税、含运费，账期 30 天 |
| B | 8.0 元/个 | 不含税，运费另算 200 元，账期 60 天 |
| C | 7.8 元/个 | 不含税不含运费，交期 21 天 |

**第一步 硬约束过滤（在前，不在后）**：C 交期 21 天 > 要求 14 天，直接淘汰。交期不满足的再便宜也不进推荐列表——**这是硬约束，不是扣分项**。

**第二步 归一化**：

| | A | B |
|---|---|---|
| 单价 | 8.5（含税） | 8.0（不含税） |
| 含税单价 | 8.5 | 8.0 × 1.13 = **9.04** |
| 小计 | 8.5 × 5000 = 42,500 | 9.04 × 5000 = 45,200 |
| 运费 | 0（含） | +200 → 45,400 |
| 账期 | 30 天 | 60 天 |
| 折现后 | ≈ **42,230** | ≈ **44,830** |

**结论：A 排第一，比 B 低约 2,600 元。B 单价看着便宜，归一化后反而贵。**

> **【A】排序和过滤是两件事**：不满足交期的供应商再便宜也不能被推荐；资质过期的、交期不满足要求的，不管多便宜都不进推荐列表。归一化之后**仍不只按成本排**，交期和账期也是业务约束，最终是综合排序，成本是主权重。
> **【A】数值由工具/SQL 计算，模型只解释不参与算术**；输出强制带单位与口径（含税/不含税、自然日/工作日），生成后数值回查。

**【C】归一化纯函数骨架**（抽成纯函数，写单测覆盖含税/不含税、阶梯价、不同账期）：

```python
def normalize(quote_row, quantity, r, lead_limit, deadline_days):
    # 硬约束先过滤
    if quote_row["lead_days"] > lead_limit:
        return None
    unit = quote_row["unit_price"] * (1 + quote_row["tax_rate"]) \
           if not quote_row["tax_included"] else quote_row["unit_price"]
    total = unit * quantity + (quote_row["freight"] or 0)
    present = total / (1 + r) ** (quote_row["payment_days"] / 365)  # 幂次折现，r 为配置项
    return {"supplier_id": quote_row["supplier_id"], "total_incl_tax": total,
            "present_value": present, "tier": quote_row["min_qty"],
            "payment_days": quote_row["payment_days"]}

def pick_tier(quote_rows, quantity):
    # 取「能满足该数量的最低单价」档位，并在对比表标出用的是哪一档
    valid = [q for q in quote_rows if q["min_qty"] <= quantity]
    return min(valid, key=lambda q: q["unit_price"]) if valid else None
```

### 9.3 异常检测（30% 标红）【A】

**【A】均价口径**（按五要素拆开）：**同规格、近 12 个月、按采购量加权、与归一化后同口径的均价**（含税/运费/账期先归一再比）。

**【A】** 30% 是**业务兜底值**（和采购顾问一起定的业务阈值，不是技术参数、不是扫描出来的最优阈值），叠加历史波动 **P95/P5 分位数自适应**，因为钢材类原材料正常波动就能到 30%；阈值走**配置项**，不同品类可配不同值（标准件 5% 就异常，定制件 30% 都正常）。**涨和跌都标**：偏高可能是虚高报价，偏低可能是错单、漏项或以次充好。

**【B｜补全待换】** 回测在 **500 单**上误报率约 **12%**；这是回测口径，别当线上实测；本项目若没做线上 A/B 就直说「离线 500 单回测，没上线上 A/B」。

**【A】异常识别做细**：不是笼统「偏离 30%」，而是分类型——规格不符 / 资质过期 / 账期超限 / 价格异常，不同类型标红严重程度不一样；**标红要给依据**：「供应商 A 单价 8.5 元/件，比该 SKU 历史均价 6.2 元高 37%，参考近 3 次成交价 6.1–6.4 元」，不是一句「异常」标签。

**【A】缺基准不猜一个均价**：价格库没有该规格历史均价 → **跳过异常检测，只输出归一化排序并标注「缺基准」**，不让模型补数值，用户能看到依据缺失。

**【A】标红后的落点（我负责的模块）**：`anomaly_flags` 非空 → 条件边进 `human_review`（`interrupt`），**标红项全部转人工、不自动定标**。比价是确定性节点，挂了由 M0 重试 2 次，仍失败转 M7 人工比价，**不会因单点失败产出错误单据**。

### 9.4 30% / 15% / 100% 三者对账【A】

三个数是**同一机制的不同侧面**：
- **30% 标红** = 异常识别规则（偏离历史均价 30% 自动标红，提示人看一眼）；
- **15% 复核率** = 结果指标（原来每单全量核对 100%，现在只有异常才进人工）；
- **采购员改选择** = 复核之后人做了不同判断的那一部分。

> **【A】安全答法**：复核率从 100% 降到 15%，是因为从「每单全量核对」改成「仅异常触发」。标红是提示，复核是真正落到人身上。有一部分标红项被自动规则排除了，或者采购员扫一眼就确认了，没进正式复核流程——具体比例【填：你项目的真实数据】。
> **降低复核率不是删规则**，而是：① 规则做细（分级处理）；② 给足依据（标红时直接摆历史均价、近几次成交价）；③ 能自动排除的不进人工。本质是**让人工复核变快，而不是把人从流程里删掉**。
> ⚠️ 面试官如果听到「标红 15% 全部转人工」，会追问标红率是多少；答不出来整套数字可信度就崩。

---

## 10. 报告与单据渲染【A 为主】

**【A】四个节点输入输出**（说不出输出 = 听说过 Agent 而不是做过）：

| 节点 | 输入 | 输出 |
|---|---|---|
| 需求解析 | 一句自然语言需求 | 结构化查询：品类、规格、数量、交期、资质要求 |
| 供应商检索 | 结构化查询 | 候选供应商列表（Top20）+ 各自报价、交期、账期、资质 |
| 比价 | 候选供应商报价 | 归一化对比表 + 推荐顺序 + 异常标红标记 |
| 报告 | 对比表 + 标红项 | 询价单（结构化输出，供采购员确认 / 发出） |

**【A】信任靠三件事，不靠模型说得自信**：
1. **可解释**：对比表里每一项归一化的计算过程可见（含税多少、运费摊了多少、账期折现多少），不是只给一个总分；
2. **可溯源**：每个供应商报价能点回原始报价记录和时间戳，报告是某个时间点的**快照**；
3. **有兜底**：异常报价不自己下结论，标红转人工复核，复核率是公开指标（15%）。

**【A】推荐理由展示什么**：归一化明细、历史价对比、标红原因、报价时间戳——**给依据不给结论**。采购员坚持选 B：**不硬拦，但填理由；标红项要二次确认；系统记录理由形成闭环**。

> 报告节点里**业务代码为主、Prompt 为辅**：compare 主体是归一化的数值计算（确定性、可单测），然后才调一次模型把对比表翻译成一句人类可读的推荐理由；parse 相反，主体是 Prompt + JSON Schema 约束，代码只负责校验和兜底。**一条原则：确定性的事交给代码，不确定性的事交给模型。**

---

## 11. 评测与指标口径（复刻的验收标准）【A + B】

### 11.1 全部指标口径表

| 指标 | 分子 | 分母 | 评测方式 | 样本 | 口径标记 |
|---|---|---|---|---|---|
| 字段抽取 91% | 正确的字段数 | 应抽取字段总数 | 冻结测试集（字段级 F1，非整单全对率 78%） | 500 条【补全】 | 【A】+【B】 |
| 基线 62.4% | — | — | 正则 + 规则模板，**同一留出集** | 同集合 | 【A】 |
| 覆盖率 +35% | 单均命中的合格供应商数 | 该品类合格供应商总数 | 500 单回测集 | 人工名录约 12 家 → 系统约 16 家 | 【A】**相对提升，不是绝对 35 个点** |
| 复核率 15% | 触发人工复核的询价单数 | 询价单数 | 同一批 500 单回测集，可复算 | 100%（每单全量逐条核对）→ 15% | 【A】绝对下降 85 点 |
| 40min→3min | — | — | 线上统计 / 人力口径 | 【填】次询价 | 【A】**不含供应商回价等待** |
| 模型侧 17s | — | — | 同步阶段**模型侧**耗时 | — | 【A】不是端到端 |
| 标红误报率 12% | — | — | 500 单回测 | 【补全】 | 【B】回测口径非线上实测 |

**【A】三个必须主动点名的口径细节**：
1. 91% 是**字段级**，不是整条需求全对率；
2. 3 分钟是**内部作业时间，不含供应商回价等待**；17s 是同步阶段**模型侧**耗时，不是端到端；
3. 35% 覆盖率分母是**符合资质的供应商数**，不是 8000 家。

**【A】3 分钟 vs 17s 的账**：3 分钟 = 180s，其中模型侧约 17s，其余是检索、归一化、单据渲染等确定性计算；被问「剩下 160 多秒干嘛了」就按这个拆（【B】计时起止点待确认）。

**【A】成果归属**：91% 是开发期用冻结测试集测出来的；3 分钟 / 35% / 15% 是上线后的线上统计（统计窗口与样本量【填】）。**不能把目标数说成结果数**；6 个月项目有上线后累计数据合理，但要说清统计区间，被问样本量与观察窗口按「讲机制不报数」处理。

### 11.2 评测集怎么建【A + B】

- 来源：历史询价单脱敏后**人工改写成口语化表达**（规避「措辞太像原文、指标虚高」）；
- 分层：**按品类分层 8:2**【B】；按线上真实意图分布做配额而非平均分；
- 标注：**双人标注 + 分歧仲裁，κ 0.87**【B】；关键字段（金额、日期、编号）100% 检查；
- **评测集与训练/调参隔离**，固定留出集不参与调参；换模型必须重定阈值；
- 字段级 F1 与整单全对率约 78% 分开报；检索侧口径是「Top20 召回内资质不符即被拦截」「覆盖率 +35%」「召回 < 8 家」这类**业务指标**，**不要硬套 Faithfulness / NDCG / Recall@K 的 RAG 口径**。

### 11.3 红线（复刻后也别讲错）【A】

- ❌ 把「层」和「节点」混着说；说需求字段里有「价格」；说 Top20 是比价环节产生的；
- ❌ 说「每步都调大模型」；说只用向量召回就够了；
- ❌ 分不清 LangGraph / PostgresSaver / MCP 三者分工；分不清 interrupt 和 thread_id；
- ❌ 分不清 91% / 35% / 15% 的分母；把 3 分钟和 17s 混为一谈；把目标数说成结果数；
- ❌ 相对提升和绝对提升混着说；不同月份口径悄悄换了还拿来比；把【补全】值当实测。

---

## 12. 工程化与部署【C｜复刻设计，机制为 A】

### 12.1 依赖与目录结构【C】

```
qiyecaigou_demo/
├── README.md                       # 导航、复刻顺序、验收清单
├── 智能采购询价Agent-复刻实现手册.md  # 本文件（自包含）
├── schema.sql                      # 第 3.1 节 PG 建表
├── es_mapping.json                 # 第 3.2 节 ES mapping
├── mcp_tools.json                  # 第 8.3 节 4 类工具 schema
├── state_and_graph.py              # 第 5.2/5.3/5.4 节 State + 条件边 + 图骨架
├── normalize.py                    # 第 9.2 节归一化纯函数与单测用例
├── analysis/sku_synonym.txt        # 同义词词典
└── config.yaml                     # 第 12.3 节配置项
```

**【C】依赖建议**（版本按 2026.06 项目起点选，注意「技术发布穿越」：Qwen3-8B 发布 2025-04-29、Qwen2.5-7B 2024-09-19、LangGraph 2024-01，均早于项目起始月）：

```
python >= 3.11
langgraph, langgraph-checkpoint-postgres
qwen3-8b（私有化部署，vLLM / LLaMA-Factory 工具链）
elasticsearch >= 8.x（IK 中文分词插件）
pydantic >= 2, fastapi, uvicorn, psycopg
mcp (Host/Client/Server SDK)
```

> 【A】选 8B 的理由：中文业务语料稳定、采购报价与供应商信息不能出内网必须私有化部署（排除闭源 API）、LoRA 工具链成熟；对比过 4B 以下字段完整性与 JSON 稳定性掉点、14B 以上收益小但推理成本与延迟上去——**状态图是串行链路，每个节点延迟会累加**，8B 是效果与成本的平衡点。

### 12.2 FastAPI 接单与异步【A + C】

**【A】** 3 分钟的流程不适合同步请求；生产化做法是「FastAPI 接单立即返回 `taskId`，后台 LangGraph 跑，前端轮询或 WebSocket 推进度」。`taskId` 幂等 + 短期去重防止采购员手快点两下起两个 task；节点之间串行（有数据依赖，后一步必须等前一步），**并发只在单个工具内部**（比如同时查 ES 物料索引和 PostgreSQL 历史报价）。

**【C】接口契约**（先定 MCP 工具契约再动手，两边并行开发）：

```yaml
POST /api/inquiry
  body: { "raw_query": "...", "user_token": "..." }
  resp: { "task_id": "...", "thread_id": "..." }   # 立即返回
GET  /api/inquiry/{task_id}
  resp: { "status": "...", "stage": "...", "interrupt_payload": null }
POST /api/inquiry/{task_id}/resume
  body: { "decision": "approve", "reason": "..." } # Command(resume=...)
```

> **【A】身份是服务端注入，不是模型传 `user_id`**；接口约定「先定 MCP 工具契约再动手」，我出工具名、参数 schema、返回结构，后端按此实现服务。

### 12.3 配置项清单【C｜默认值来自 A 口径】

```yaml
max_retry: 2              # 【A】回退上限 2 次
min_recall: 8             # 【A】召回 < 8 家触发放宽（业务兜底值）
top_k: 20                 # 【A】Top20 供应商粒度
anomaly_threshold: 0.30   # 【A】偏离历史均价 30% 标红，按品类可配
price_window_months: 12   # 【A】同规格近 12 个月、按采购量加权
capital_rate_r: null      # 【B】年化资金成本率，配置项不硬编码，需实测/财务给定
qual_valid_filter: "valid_to >= 交付日"   # 【A】硬约束，不可放宽
region_relax_order: ["同区", "邻近区", "全国"]  # 【C】放宽顺序示例
category_relax_order: ["同品类", "上级品类"]      # 【C】
pg_dsn: "postgresql://..." 
es_hosts: ["http://localhost:9200"]
thread_id_ttl: "7d"       # 【C】checkpoint 保留周期，与业务对齐
```

> 【A】阈值写在配置里而不是硬编码在图里，方便业务调整；这些是和采购顾问一起定的业务规则。**骨架和红线固化，模型不能自己选绕过。**

### 12.4 可观测（把复盘那条补上）【A + C】

**【A】复盘原话**：「如果重做，我会在接入阶段就记录每个节点的耗时和失败原因，让优化有数据依据。当时没有这个数据，优化只能靠感觉。」——复刻时直接实现：

- 每个节点记录：**耗时、输入输出大小、Token 消耗、失败原因、异常类型**；
- 每个条件边判定记录：State 快照 + 判定结果（可回放定位，不用重跑 LLM）；
- 网关留痕一行结构见 8.4；审计日志覆盖 prompt/trace 且**写入前脱敏**；
- 边界用例集：字段缺失、候选为空、报价全为空、工具超时，每种一条专门回归。

### 12.5 单测清单【C】

| 被测 | 用例 |
|---|---|
| 条件边纯函数 | 每种 State 组合一条：`missing_fields` 非空 / `recall_count` 7 与 8 / `anomaly_flags` 空与非空 / `retry_count` 0/1/2/3 |
| 归一化纯函数 | 含税×不含税、含运费×不含、账期 30/60/7、阶梯价档位边界、交期超限返回 None、r 变更影响排序 |
| 幂等 | 同 `(供应商ID, 询价单号)` 重复回价覆盖且 version+1；乱序按 ID 归位；TTL 过期靠业务唯一约束 |
| 恢复 | 进程重启后 `thread_id` 重载不重跑已完成节点；`interrupt` 后 `Command(resume=...)` 续跑；先校验外部世界状态 |
| 网关 | 越权返 403 并记审计、不降级放行；参数非法 ≤2 次重填；结构化错误不抛给 LLM |
| 检索 DSL | 资质过期必被 filter 排除；M8×30 不召回 M10；同义词扩展命中「螺丝」 |

---

## 13. 复刻步骤与验收清单

### 13.1 按顺序做（14 步）

1. 按 `schema.sql` 建 PG 表；按 `es_mapping.json` 建索引与同义词词典，配别名 `supplier_sku`。
2. 灌样例数据：8000 家供应商、20 万 SKU、`supplier_sku` 多对多、资质（含几条**已过期**用于验硬约束）、阶梯价报价、近 12 个月历史成交价。
3. 跑增量同步任务（`updated_at` 水位线），验 ES 文档数与「供应商×可供物料」粒度自洽；跑每日资质过期标记重建，验别名切换不「重新灌一遍」。
4. 实现 `InquiryFields`（Pydantic）+ Qwen3-8B structured output；资质要求按品类规则表**派生**、交期换算绝对交付日由规则算；**不把派生算进 91% 评测**。
5. 按 `state_and_graph.py` 定义 State、9 个节点、条件边纯函数、`PostgresSaver`、`interrupt_before`。
6. 实现 `PostgresSaver` 挂起/恢复与 `quote_response` 幂等（`供应商ID + 询价单号`）、动作台账、齐套判断。
7. 实现 4 类 MCP tools 与网关：身份服务端注入、品类级行权限、参数校验、调用留痕；错误结构 `code+message+retryable`。
8. 实现检索 DSL：硬约束 filter 前置、规格 keyword term、BM25 + 同义词、账期 `function_score` 排序因子、Top20 供应商聚合与「部分可供」标记。
9. 实现 `normalize.py` 与异常检测：三步归一化、阶梯价取档、P95/P5 自适应、缺基准标「缺基准」、涨和跌都标。
10. 实现 `report` 渲染：归一化明细、历史价对比、标红原因、报价时间戳；采购员改选填理由形成闭环。
11. 接 FastAPI：`taskId` 幂等接单、异步任务、轮询/WebSocket、`/resume` 人工决定入口。
12. 建评测集：历史询价单脱敏改写成口语化、按品类分层 8:2、双人标注；跑字段级 F1 与整单全对率。
13. 跑 500 单回测，对账覆盖率（12 家→16 家 = 相对 +35%）与复核率（100%→15%）；记录 3 分钟构成与模型侧 17s。
14. 按 13.2 验收清单逐条打勾，再按第 14 章练口播。

### 13.2 验收清单（逐条可验）

- [ ] 输入「M8 不锈钢螺栓 5000 个，两周内到货」→ 五类字段 + `missing_fields` 正确，`qualifications` 由规则表派生
- [ ] 构造缺字段输入 → 走 `clarify`，第 3 次回退转人工录入（上限 2 次）
- [ ] 构造召回 7 家 → 走 `relax` 放宽地域/品类；**需求字段不变、资质硬约束不放宽**
- [ ] 构造「螺丝」→ 同义词扩展命中；构造 M8×30 → **不召回 M10**
- [ ] 构造资质过期供应商 → 在 `filter` 阶段即排除，不进 Top20
- [ ] Top20 返回 **20 家供应商**（不是 20 个 SKU），每条带可供物料、资质快照、账期、匹配置信度
- [ ] 用 9.2 算例跑归一化：C 被交期淘汰，A ≈ 42,230 排第一，B ≈ 44,830
- [ ] 构造偏离 30% 报价 → 标红给依据（历史均价、高 37%、近 3 次成交价）→ `interrupt` 挂起 → 人审后 `Command(resume=...)`
- [ ] 构造价格库无该规格均价 → 跳过异常检测、标注「缺基准」，**不猜均价**
- [ ] 杀进程后用同一 `thread_id` 重载 → 从下个 super-step 继续，不重跑已完成节点，不重复发询价
- [ ] 重复回价 → 覆盖同一条且 version+1；乱序按 ID 归位；部分回价标「未齐」
- [ ] 构造越权调用 → 网关拒绝并记审计，**不降级放行**；异常以结构化错误返回，不抛给 LLM
- [ ] 归一化公式与模板拼接**直连不过网关**；条件边判定是纯函数
- [ ] 每个节点有耗时/Token/失败原因日志；边界用例集 4 类全过
- [ ] 所有【A】数字在评测报告里能对上口径；所有【B】值明确标注待换，没有以补全值冒充实测

---

## 14. 复刻之后的面试口径（做什么就要讲得出什么）

### 14.1 60 秒总述（背）【A】

> 制造企业采购询价，原来靠人工查名录、发询价、逐条对齐报价，一次 40 分钟；名录滞后容易漏掉合格供应商，资质过期的又没被及时拦下，各家报价含税、运费、账期口径不一也没法直接比。
> 我把它做成一条 Agent 链路：Qwen3-8B 把口语化需求抽成结构化字段（品类、规格、数量、交期、资质，字段准确率 91%）；ES 索引 20 万 SKU、8000 家供应商，用 BM25 加规格精确匹配加同义词词典召回 Top20，资质和有效期做硬约束；比价环节按含税、运费、账期归一化排序，偏离历史均价 30% 的标红转人工。
> 编排上用 LangGraph 建 State 和条件边，字段缺失、召回不足、报价异常分别走澄清、放宽检索、人工复核三条分支，回退上限 2 次；用 PostgresSaver 持久化 State 快照，图内确认用 interrupt，跨小时等回价就按 thread_id 重载 checkpoint 接着跑；工具统一由 MCP 封装成网关，还做了品类级行权限和调用留痕。
> 结果是内部作业 40 分钟压到 3 分钟，不含供应商回价等待，人工复核率从 100% 收敛到 15%，合格供应商覆盖率相对提升 35%。

### 14.2 三个可下钻细节（证明真做过）【A】

`recall_count < 8`、回退上限 2 次、`有效期 >= 交付日`。配套：2 个被否方案（纯向量、单一大 Prompt）、1 个事故/降级（比价组件挂了转 M7 人工）、1 组可验算数字（12 家→16 家 = 相对 +35%）。

### 14.3 亮点三句式（35 场高频题）【A】

- 机制一句：「把资质与有效期做成检索前置硬约束 + 账期作排序因子，让不合格供应商在 Top20 召回内就被拦截」；
- 差异一句：「人工名录基线约 12 家 → 系统约 16 家，覆盖率相对 +35%，复核从全量收敛到 15%」；
- 代价一句：「代价是词典要持续维护、资质有效期要每日增量重建」。

### 14.4 兜底三句式【A】

① 这块我了解思路，具体细节没深入过 ② 我的理解是 XX ③ 如果让我现在做，我会先 XX 再 XX。
**不编精确数**：记不准就说「量级 / 口径 + 我的理解 + 如果让我做我会先……」，比硬编强十倍。

---

## 15. 附录

### 15.1 数字速查【A】

`20万SKU` · `8000家供应商` · `Top20` · `字段抽取91%` · `整单全对率约78%` · `正则基线62.4%` · `40分钟→3分钟` · `模型侧17s` · `复核率100%→15%` · `覆盖率+35%` · `偏离均价30%标红` · `回退上限2次` · `召回<8家` · `人工名录12家→系统16家` · `500单回测集`

### 15.2 配置项速查

见 12.3；核心五个：`max_retry=2`、`min_recall=8`、`top_k=20`、`anomaly_threshold=0.30`、资质 `valid_to >= 交付日`（不可放宽）。

### 15.3 本手册的来源文件（口径追溯）

| 文件 | 抽取内容 |
|---|---|
| `01_张宏-AI算法工程师简历.md` | 项目背景、职责 4 条、项目描述 3 条、技术栈 |
| `02_面试口述逐字稿.md` | 4.1 采购逐字稿、业务背景、三个难点 |
| `03_项目表述文档.md` | 3.1–3.7 概况/架构/核心工作/难点/成果/贡献 |
| `04_重点项目-智能采购询价Agent.md` | 60 秒与 2 分钟版、State/条件边/恢复、MCP、检索、比价算例、22 条快答、12 项待填、红线 |
| `05_采购询价-深度题库100题.md` | 100 题中的实现细节：字段示例、ES mapping/DSL、MCP schema、归一化公式、阶梯价、阈值、评测口径、幂等 |
| `07_时间线与周期口径-应答卡.md` | 6 个月指标采集窗口、讲机制不报数、判错信号 |
| `08_面试追问精讲-HTML高频题匹配详答.md` | State 8 字段、四类分支判定表、索引字段用途、网关四件事、归一化/均价/覆盖率口径、幂等键、红线 |
| `00_规划总览_时间线与口径.md` | 时间线、数字口径速查、★ 背景痛点方向 |

> 本手册不增删任何【A】口径；【C】仅补复刻所需实现细节。若与上述材料冲突，**以材料为准**并回来订正本手册。

---

*生成时间：2026-12-17 ｜ 配套文件见同目录 `README.md`*


