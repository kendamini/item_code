@echo off
REM 智能采购询价 Agent 复刻工程 · Windows 侧真链路验证（uv 版；虚拟机服务起来后执行）
REM 注意：app/config.py 只读环境变量、不加载 .env 文件，故此处显式 set。
cd /d F:\qiyecaigou_demo\impl

echo == [0/6] uv 同步环境（.venv / uv.lock）==
uv sync
if errorlevel 1 goto :fail

echo == [1/6] 编译校验 ==
uv run python -m compileall -q app scripts tests state_and_graph.py normalize.py
if errorlevel 1 goto :fail

echo == [2/6] 离线确定性验收用例（MOCK_MODE=1） ==
set MOCK_MODE=1
uv run python -m unittest discover -s tests -v
if errorlevel 1 goto :fail

echo == [3/6] 切到真链路 ==
set MOCK_MODE=0
set PG_DSN=postgresql://qiyecaigou:qiyecaigou@192.168.88.101:5432/qiyecaigou
set ES_HOSTS=http://192.168.88.101:9200
set ES_INDEX_ALIAS=supplier_sku
set QWEN_ADAPTER=mock

echo == [4/6] 建表 / 建索引 / 样例 / 增量同步 ==
uv run python -m scripts.init_db
if errorlevel 1 goto :fail
uv run python -m scripts.seed_data --scale small --write-pg
if errorlevel 1 goto :fail
uv run python -m scripts.sync_es --rebuild-expired
if errorlevel 1 goto :fail

echo == [5/6] 评测口径对账 ==
uv run python -m scripts.eval

echo == [6/6] 启动服务 http://localhost:8000/docs ==
echo 服务启动后按手册 13.2 的 15 条逐条验收
uv run python -m uvicorn app.api:create_app --factory --host 0.0.0.0 --port 8000
goto :eof

:fail
echo.
echo [失败] 检查 uv 是否可用 / 虚拟机服务：docker compose ps / curl http://192.168.88.101:9200/_cluster/health
exit /b 1
