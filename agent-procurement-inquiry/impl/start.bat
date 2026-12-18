@echo off
REM 智能采购询价 Agent 系统（复刻）启动脚本 · uv 版
REM 默认离线模式 MOCK_MODE=1（不依赖 PG/ES）；加 --full 走本机 docker compose 的 PG+ES。
REM Docker 在虚拟机时不要用 --full：虚拟机跑 vm_start.sh，Windows 跑 run_full.bat。
cd /d %~dp0
set PYTHONPATH=%CD%;%PYTHONPATH%

echo == [0/5] uv 同步环境（.venv / uv.lock）==
uv sync
if errorlevel 1 goto :fail

echo == [1/5] 编译校验 + 验收用例 ==
uv run python -m compileall -q app scripts tests state_and_graph.py normalize.py
uv run python -m unittest discover -s tests -v
if errorlevel 1 goto :fail

if "%1"=="--full" (
  echo == [2/5] 起 PG + ES ==
  docker compose up -d
  set MOCK_MODE=0
  echo == [3/5] 建表/建索引/样例/增量同步 ==
  uv run python -m scripts.init_db
  uv run python -m scripts.seed_data --scale small --write-pg
  uv run python -m scripts.sync_es --rebuild-expired
) else (
  echo == [2/5] 离线模式：跳过 docker（--full 启用 PG+ES）==
  set MOCK_MODE=1
  echo == [3/5] 离线建表/样例/同步 ==
  uv run python -m scripts.init_db
  uv run python -m scripts.seed_data --scale small
  uv run python -m scripts.sync_es --rebuild-expired
)

echo == [4/5] 评测 ==
uv run python -m scripts.eval

echo == [5/5] 启动服务 http://localhost:8000/docs ==
uv run python -m uvicorn app.api:create_app --factory --host 0.0.0.0 --port 8000
goto :eof

:fail
echo.
echo [失败] 检查 uv 是否可用、依赖是否装好：uv --version / uv sync
exit /b 1
