你是资深 Python 后端 / Agent 工程师。工作目录 F:\qiyecaigou_demo。任务：按现成规格从零复刻「智能采购询价 Agent 系统」，产出可运行工程代码。直接开工，不要先问我要选项。

【第一步：先读，别跳过】
按序读完：README.md → 智能采购询价Agent-复刻实现手册.md（唯一权威规格，15 章）→ schema.sql / es_mapping.json / mcp_tools.json / state_and_graph.py / normalize.py / config.yaml / analysis/sku_synonym.txt。后 7 个是已给的骨架起点，不是参考样例：复制到 impl/ 再扩展，不要在原路径改、不要另起一套。骨架与手册冲突时以手册为准，并在回复里列出冲突点。

【口径铁律 · 最容易做错】
手册三级标注：【A｜材料确认】必须实现且对外一致；【B｜补全待换】一律做成 config.yaml 配置项 + TODO 注释，禁止编数、禁止写死；【C｜复刻设计】按工程判断落地，但不得当成简历实测口径讲。
禁用词与禁用方案：多智能体、四个智能体、A2A、MySQL、binlog、「容易漏掉资质不符的供应商」。
- 编排一律 LangGraph 状态图 + 条件边，业务步骤叫「节点」；数据库一律 PostgreSQL；增量同步用 CDC / 逻辑复制。
- 背景痛点只能写成：名录滞后漏掉合格供应商 + 资质过期没被及时拦下 + 含税 / 运费 / 账期口径不一难以比价。
- 职责边界：需求解析（Qwen3-8B、91%）与比价归一化规则是队友和采购顾问做的，我只接结构化输出与归一化函数；代码注释与文档里别写成自己设计。
- 数字口径：3 分钟不含供应商回价等待、17s 是同步阶段模型侧、+35% 分母是符合资质的供应商数且为相对提升、15% 是异常单占比、91% 为字段级。

【实现范围 · 按手册 13.1 的 14 步做】
技术栈固定：LangGraph（StateGraph / 条件边纯函数 / PostgresSaver / interrupt_before / thread_id）、PostgreSQL、Elasticsearch 8.x、MCP tools 网关、FastAPI、Pydantic v2、Qwen3-8B 私有化（允许 mock adapter，不依赖闭源 API）。
必须落地的机制：
1) State 8 字段最小集 + 三个条件边纯函数（route_after_parse / route_after_retrieve / route_after_compare），回退上限 2 次、超限转人工；条件边不交给模型裁量。
2) 恢复：interrupt 图内人审 与 thread_id 重载 checkpoint 严格区分；幂等键固定 `供应商ID + 询价单号`（不由模型 / UUID / 调用次数生成），配动作台账；恢复的是状态不是副作用。
3) ES：供应商×可供物料粒度；资质与有效期 `valid_to >= 交付日` 硬约束 filter 前置且绝不后置放宽；规格 keyword term + BM25 + 同义词词典；账期只做排序因子；召回 < 8 只放宽地域 / 品类、不回退需求；M8×30 不得召回 M10；Top20 是 20 家供应商不是 20 个 SKU。
4) MCP 网关：4 类 tools 按 mcp_tools.json；品类级行权限越权拒绝 + 审计留痕、不降级放行；归一化公式与模板拼接直连不过网关；错误结构 code + message + retryable。
5) 归一化：含税 → 运费摊薄 → 账期折现；折现默认幂次 total/(1+r)^(D/365) 并保留线性开关，r 取 config；排序前先过滤；偏离历史均价 30% 标红（涨和跌都标、缺基准标「缺基准」不猜均价），标红全部转人工、不自动定标。
6) FastAPI：taskId 幂等接单立即返回、后台跑图、轮询 / WebSocket、/resume 人工决定入口；节点之间串行，并发只在单个工具内部。
7) 评测：冻结测试集 / 灰度对照、字段级与整单、P99 计时起点按手册第 11 章；样例数据可程序化生成（8000 家 / 20 万 SKU 规模自洽即可），不要虚构真实业务数据或实测数字。

【输出位置】
代码全部新建在 F:\qiyecaigou_demo\impl\（按手册 12.1 目录结构组织），附 requirements.txt / .env.example / docker-compose.yml（PG + ES）/ 启动脚本 / eval 脚本 / impl\README.md（启动命令与架构说明）。
已有 9 个规格文件（手册、README.md、schema.sql、es_mapping.json、mcp_tools.json、state_and_graph.py、normalize.py、config.yaml、analysis/sku_synonym.txt）一律只读：不改、不覆盖、不删。
只读参考，禁止任何写入：C:\Users\Admin1\Desktop\简历面试\飞书\修订后、F:\itheima\eduagent、F:\itheima\edu_agent。

【工作方式】
按 13.1 顺序推进，每完成一步回一句「步骤 N 完成 + 产出文件」。手册没写清或属【B】的，用配置项 / TODO 占位并汇总成「待确认清单」，不自行编造数值或口径。不要重构手册已定死的机制，不要引入规格外的新架构词。

【验收 · 最后必须交】
- python -m py_compile 全部 .py；三个条件边的 7 组用例全对；normalize.py 算例：C 因交期 21 天 > 14 天被淘汰、A ≈ 42,230 排第一、B ≈ 44,830。
- 按手册 13.2 的 15 条验收清单逐条给「通过 / 未通过 / 不适用」。
- 输出：文件树、启动命令、待确认清单、验收结果。
