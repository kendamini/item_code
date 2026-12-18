# 智能采购询价 Agent 系统 · 复刻工程（impl/）

按 `智能采购询价Agent-复刻实现手册.md`（唯一权威规格）13.1 的 14 步复刻出的可运行工程。
原 9 个规格文件一律只读；本目录骨架文件由它们**复制后扩展**，不另起一套。

## 口径边界（先读）

- **【A｜材料确认】** 全部对外一致：LangGraph 状态图 + 条件边纯函数、PostgreSQL、interrupt 与
  thread_id 严格区分、幂等键 `供应商ID + 询价单号`、资质 `valid_to >= 交付日` 硬约束前置、
  账期只作排序因子、归一化含税→运费摊薄→账期折现、30% 标红转人工、Top20 是 20 家供应商。
- **【B｜补全待换】** 一律 `config.yaml` 配置项（`null`）+ TODO 注释，禁止编数写死；见「待确认清单」。
- **【C｜复刻设计】** 只解决「怎么做出来」，不当简历实测口径讲。
- **职责边界**：需求解析（Qwen3-8B / 91%）与比价归一化规则是队友和采购顾问做的，
  本工程只接结构化输出与归一化函数；本人负责状态编排、检索工具、工具网关。
- **数字口径**：3 分钟不含供应商回价等待；17s 是同步阶段模型侧；+35% 分母是符合资质的
  供应商数且为相对提升；15% 是异常单占比；91% 为字段级。
- 增量同步用 `updated_at` 水位线，规模变大改 **CDC / 逻辑复制**（PostgreSQL 逻辑复制槽）。

## 目录结构（文件树）

```
impl/
├── README.md                    # 本文件：启动命令 / 架构 / 冲突点 / 待确认清单 / 验收结果
├── pyproject.toml               # uv 依赖声明（package=false；与 requirements.txt 一致）
├── uv.lock                      # uv 锁定文件（可复现环境）
├── .python-version              # uv 解释器版本（3.11）
├── requirements.txt             # pip 用户的依赖清单（uv 以 pyproject.toml / uv.lock 为准）
├── .env.example                 # 环境变量样例（【B】项留空 = 待核）
├── docker-compose.yml           # PostgreSQL 16 + Elasticsearch 8.13（IK 插件见启动命令）
├── start.sh / start.bat        # 启动脚本（默认 mock；--full 走 PG+ES）
├── config.yaml                 # 骨架复制扩展：全部配置项与【B】TODO
├── schema.sql                   # 骨架复制：PG 建表（3.1）
├── es_mapping.json             # 骨架复制：supplier_sku_doc mapping（3.2）
├── mcp_tools.json              # 骨架复制：4 类 tools + 网关规则（8.3）
├── state_and_graph.py          # 骨架复制扩展：State / 3 条件边纯函数 / 7 用例 / 9 节点 / 图编译
├── normalize.py                # 骨架复制扩展：归一化 + 阶梯价 + 异常检测 + 9.2 算例
├── analysis/sku_synonym.txt    # 骨架复制：同义词词典（数字编号禁止改写）
├── app/
│   ├── config.py               # config.yaml + 环境变量覆盖；【B】None 不编数
│   ├── demo_fixtures.py        # 程序化小规模样例（离线验收，非真实业务数据）
│   ├── db.py                   # Repository：PostgresRepository / InMemoryRepository
│   ├── fields.py               # 步骤4：InquiryFields(Pydantic v2) + Qwen3-8B mock adapter + 规则派生
│   ├── gateway.py              # 步骤7：身份注入 / 品类行权限 / 参数校验 / 审计留痕
│   ├── tools.py                # 步骤7：4 类 MCP tools handler
│   ├── retrieval.py            # 步骤8：DSL / 同义词 / 硬 filter 前置 / Top20 供应商聚合
│   ├── recovery.py             # 步骤6：幂等键 / 动作台账 / 齐套判断 / 外部世界状态校验
│   ├── offline_graph.py        # 【C】无 langgraph 时同语义离线执行器（验收可跑）
│   ├── observability.py        # 步骤12.4：节点耗时/输入输出/异常、条件边判定回放
│   ├── nodes.py                # 步骤5：9 个节点实现（串行；副作用对象不进 State）
│   ├── report.py               # 步骤10：询价单渲染 / 改选填理由闭环
│   └── api.py                  # 步骤11：FastAPI（taskId 幂等 / 后台跑图 / 轮询 / WS / resume）
├── scripts/
│   ├── check_services.py       # 步骤0：只读探测 PG/ES 是否就绪（返回码 0/1）
│   ├── init_db.py              # 步骤1：建表 + 建索引 + 别名（IK 缺失降级留痕）
│   ├── seed_data.py            # 步骤2：程序化 8000 家 / 20 万 SKU 规模自洽样例
│   ├── sync_es.py              # 步骤3：水位线增量同步 + 资质过期标记重建 + 别名切换
│   └── eval.py                 # 步骤12-13：冻结测试集 / 灰度对照 / P99 / 500 单口径对账
├── tests/                      # 28 条验收单测（条件边 7 组 / 归一化算例 / 13.2 机制项）
│   ├── test_condition_edges.py
│   ├── test_normalize.py
│   └── test_acceptance.py
└── eval/                       # 运行产物：seed_stats.json / eval_report.json
```

## 启动命令

**完整启动步骤与使用手册见上一级目录 `../启动步骤与使用手册.md`**（含虚拟机服务、环境变量、接口示例、故障排查）。以下为速览。

**Python 环境用 uv**（`uv.lock` 锁定，Python 3.11.9）。所有命令都在 `impl` 目录下用 `uv run` 跑，不用手动激活 venv。

```bash
cd F:\qiyecaigou_demo\impl

# ⓪ 建/同步环境（首次或改过 pyproject.toml 后）
uv sync
uv run python -m scripts.check_services   # 只读探测虚拟机 PG/ES 是否就绪

# ① 离线验收（默认 MOCK_MODE=1，不需要 PG/ES：28 条用例 + 起服务）
bash start.sh            # Windows: start.bat（脚本内部已是 uv sync + uv run）

# ② 真链路（Docker 在虚拟机 192.168.88.101 里的正确路径）
#    虚拟机：bash vm_start.sh   →  Windows：run_full.bat（uv 版）
#   ★ 不要用 start.sh --full / start.bat --full：它们第一句就调本机 docker compose，
#     本机 Docker daemon 未运行，会直接失败。

# ③ 分步执行
uv sync
uv run python -m compileall -q app scripts tests state_and_graph.py normalize.py
uv run python -m unittest discover -s tests -v
uv run python -m scripts.init_db                 # 步骤1
uv run python -m scripts.seed_data --scale small # 步骤2（--scale full 为 8000 家/20 万 SKU 量级）
uv run python -m scripts.sync_es --rebuild-expired  # 步骤3
uv run python -m scripts.eval                  # 步骤12-13
uv run python -m uvicorn app.api:create_app --factory --port 8000   # 服务，文档 /docs
```

> 裸 `python`（不走 `uv run`）用的是系统/全局环境，依赖可能不全；统一 `uv run python ...`。

**环境变量坑**：`app/config.py` 只读环境变量 + `config.yaml`，**不加载 `.env` 文件**——把
`.env.example` 复制成 `.env` 不生效。真链路必须显式 `set MOCK_MODE=0`、`PG_DSN`、`ES_HOSTS`、
`ES_INDEX_ALIAS`（`run_full.bat` 已设好）。

接口：`POST /api/inquiry` → `{task_id, thread_id}` 立即返回；`GET /api/inquiry/{task_id}` 轮询；
`POST /api/inquiry/{task_id}/resume` 人工决定；`POST /api/inquiry/{task_id}/restart` 按 thread_id 重载；
`WS /api/inquiry/{task_id}/ws` 进度推送；`GET /health` 模式自检。
默认样例会触发 30% 标红 → `waiting_human`，**需调 `/resume` 才到 `done`**，不是卡死。

## 架构说明

```
FastAPI（taskId 幂等接单，身份服务端注入）
  └─ LangGraph StateGraph（9 节点 / 3 条件边纯函数 / 回退上限 2 次）
       checkpointer = PostgresSaver（生产）｜离线同语义执行器（MOCK_MODE=1）
       interrupt_before=["human_review"]（图内人审）≠ thread_id 重载 checkpoint（跨进程恢复）
  ├─ MCP 网关（4 类 tools：search_suppliers / price_library / qualification_master / render_inquiry）
  │    身份注入 · 品类级行权限（越权 403 + 审计、不降级放行）· 参数校验 · 一行结构化留痕
  ├─ 直连不过网关：归一化公式 / 模板拼接 / 条件边布尔判定
  └─ ES（供应商×可供物料粒度，硬 filter 前置 + spec term + BM25 + 同义词）
       ↕ updated_at 水位线增量同步（规模化 → CDC / 逻辑复制）
     PostgreSQL（源库 / 报价 / 资质 / checkpoint / 幂等 / 台账 / 审计）
```
- 节点之间**串行**（有数据依赖），并发只在单个工具内部；副作用对象不进 State。
- 主链 `parse → retrieve → compare → report`；条件边：`missing_fields`→clarify、
  `recall_count < 8`→relax（只放宽地域/品类、需求不变、硬约束不放宽）、`anomaly_flags`→human_review。
- 两次检索（查 SKU → 查供应商）聚合成 **20 家供应商**，带可供物料/资质快照/账期/匹配置信度、
  「部分可供」标记；精确报价回 PostgreSQL 取，ES 只放 `price_snapshot` 粗筛排序。

## 骨架与手册冲突点（以手册为准）

| # | 冲突 | 处理 |
|---|---|---|
| 1 | 手册 12.3 `capital_rate_r: null`【B】；骨架 `config.yaml` 填 `0.08`（核对推定） | 还原 `null` + TODO；`0.08` 只留在 `normalize.py` 作 9.2 算例复现常量，不作业务配置/实测口径 |
| 2 | 手册 7.2 完整 DSL 与 `es_mapping.json._example_query` 把 `max_payment_days lte:60` 放进 `filter`，与【A】「账期只做排序因子、不作硬约束」冲突 | 以【A】为准：账期**不进 filter**，只影响排序 |
| 3 | 手册 7.2 / `_example_query` 把 `function_score` 与 `query` 平级（非法 ES 请求体） | 可运行实现改为 `function_score` 包裹 `bool.query`；加权口径不变 |
| 4 | 手册 5.2 讲「State 8 字段最小集」，骨架 TypedDict 是 10 字段（多 `recall_count`/`missing_fields`） | 手册 5.2【C】已说明是提升到顶层便于纯函数判定；对外讲 8 字段，实现保留 10 |
| 5 | 手册 9.2【C】签名含 `deadline_days`；骨架 `normalize.py` 用 `discount_mode` 并保留线性开关 | 以骨架为准（手册正文要求「保留线性模式开关」） |
| 6 | 手册 0.3 复刻路线 11 步 / 13.1 是 14 步 / README 速览 14 步 | 以 13.1 的 14 步为准（任务指定） |
| 7 | 骨架 `config.yaml` 比手册 12.3 多 `es_index_alias`/`gateway_must_pass`/`direct_call` | 【C】扩展项，保留（对应 8.4 走网判定固化） |

## 待确认清单（【B】+ TODO，未自行编造数值或口径）

`config.yaml` 中以下项为 `null` + TODO，`.env.example` 留空；`scripts/eval.py` 报告统一标注
「需核一下」，**不以补全值冒充实测**：

1. `capital_rate_r` 年化资金成本率与 `capital_rate_source`（采购顾问/财务给定）；折现公式幂次/线性上场前定死一个。
2. 评测口径：`eval_testset_size`、`eval_holdout_ratio`、`eval_agreement_kappa`、
   `eval_backtest_orders`、`eval_false_positive_rate`（回测口径非线上实测）、`online_stat_window`。
3. 3 分钟 / 17s 的**计时起止点**（手册 11.1 标【B】）。
4. 私有化 Qwen3-8B 的 `base_url` 与 `vllm_http` adapter 采样参数；当前用 mock adapter 跑机制。
5. 服务端身份注入的真实 token 校验 / 品类-角色映射；ES 侧 IK 插件版本与安装。
6. 图改版后旧 checkpoint 的版本化迁移或「旧单走人工续跑」策略（手册 6.3）。
7. 30% 阈值按品类差异化、P95/P5 自适应的品类配置；标红率与被自动排除占比（手册 9.4【填】）。

## 验收结果

**编译**：`uv run python -m compileall` 全部 `.py` 通过（app/、scripts/、tests/、state_and_graph.py、normalize.py）。
**条件边**：7 组用例全对（回退上限 2 次、超限转人工、纯函数不交模型裁量）。
**归一化算例**：C 因交期 21 天 > 14 天被淘汰；A ≈ 42,230 排第一；B ≈ 44,830。
**单测**：28 条全过（`uv run python -m unittest discover -s tests -v`）。
**禁用词**：多智能体 / 四个智能体 / A2A / MySQL / binlog /「容易漏掉资质不符的供应商」零命中。

按手册 **13.2 的 15 条**逐条：

| # | 验收项 | 结果 | 依据 |
|---|---|---|---|
| 1 | 输入「M8 不锈钢螺栓 5000 个，两周内到货」→ 五类字段 + `missing_fields`，资质规则派生 | 通过 | `test_five_fields_and_rule_derived_quals` |
| 2 | 缺字段 → `clarify`，第 3 次回退转人工录入（上限 2 次） | 通过 | `test_clarify_third_fallback_to_human` |
| 3 | 召回 7 家 → `relax` 只放宽地域/品类，需求字段不变、硬约束不放宽 | 通过 | `test_recall_seven_goes_relax_node`、`test_relax_keeps_hard_and_demand` |
| 4 | 「螺丝」同义词命中；M8×30 不召回 M10 | 通过 | `test_synonym_and_spec_term` |
| 5 | 资质过期供应商在 `filter` 阶段即排除，不进 Top20 | 通过 | `test_expired_qual_excluded_by_filter` |
| 6 | Top20 返回 **20 家供应商**（非 20 SKU），每条带可供物料/资质快照/账期/匹配置信度 | 通过 | `test_top20_is_suppliers`（recall_count=20） |
| 7 | 9.2 算例：C 淘汰、A≈42,230 第一、B≈44,830 | 通过 | `test_92_canonical_example` / `python normalize.py` |
| 8 | 偏离 30% 标红给依据 → `interrupt` 挂起 → `Command(resume=...)` | 通过 | `test_anomaly_interrupt_and_resume` |
| 9 | 价格库无均价 → 跳过异常检测、标「缺基准」、不猜均价 | 通过 | `test_missing_baseline`、`test_anomaly_up_down_and_missing_baseline` |
| 10 | 杀进程后同一 `thread_id` 重载，从下个 super-step 继续、不重跑、不重复发询价 | 通过 | `test_thread_id_restart_no_replay` |
| 11 | 重复回价覆盖同条 + version+1；乱序按 ID 归位；部分回价标「未齐」 | 通过 | `test_repeat_and_out_of_order` |
| 12 | 越权拒绝 + 记审计、不降级放行；结构化错误不抛给 LLM | 通过 | `test_forbidden_not_downgraded`、`test_boundary_cases` |
| 13 | 归一化公式/模板拼接直连不过网关；条件边为纯函数 | 通过 | `test_direct_call_vs_gateway`、`test_pure_functions_no_model` |
| 14 | 每节点耗时/Token/失败原因日志；边界用例集 4 类全过 | 通过 | `test_node_and_edge_logs_recorded`、`test_boundary_cases` |
| 15 | 所有【A】数字能对上口径；所有【B】标注待换，无补全值冒充实测 | 通过 | `eval/eval_report.json` + `config.yaml` TODO + 待确认清单 |

说明：MOCK_MODE=1 下 PostgreSQL/ES/langgraph/pydantic 走同语义离线实现，
生产路径 `build_app(use_offline=False)` 用真 `StateGraph + PostgresSaver`，
`app/db.py` 用 `PostgresRepository` 参数化 SQL，`app/retrieval.py` 用 `EsSearcher`。
评测脚本产出的是**程序化样例 / 口径对账 / 离线机制演示**，不是真实业务数据或实测数字。
