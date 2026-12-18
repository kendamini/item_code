@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo  [鲸灵] 没有找到 python。
  echo  请先安装 Python 3.8+，或在命令行里手动运行：
  echo      python server/app.py
  echo.
  pause
  exit /b 1
)

echo.
echo  鲸灵 · DeepSeek 鲸鱼娘数字人 0.2
echo  ---------------------------------
echo  正在启动本地服务 http://127.0.0.1:8787
echo  关闭弹出的服务窗口即可停止。
echo.

start "鲸灵服务" cmd /k python server\app.py
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:8787"

endlocal
