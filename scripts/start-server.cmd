@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
  echo [错误] 找不到 .venv\Scripts\python.exe，请先在仓库根目录创建虚拟环境
  pause
  exit /b 1
)

echo 重启当前仓库的 8080 开发服务。只接管本启动器登记的进程。
echo 不认识的监听进程会被拒绝，不会按端口误杀。
".venv\Scripts\python.exe" scripts\dev_server.py --port 8080
if errorlevel 1 (
  echo.
  echo [错误] 开发服务启动失败，请查看上方输出。
  pause
  exit /b 1
)
echo 运行版本已输出；服务正在独立进程运行。
pause
