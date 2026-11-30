@echo off
rem 个人智库启动脚本（Windows）：双击运行，或在命令提示符里执行 start.bat
chcp 65001 >nul
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
  py -3 server\app.py %*
  goto :end
)
where python >nul 2>nul
if %errorlevel%==0 (
  python server\app.py %*
  goto :end
)
echo 没有找到 Python。请先安装 Python 3.9 或更高版本（https://www.python.org/downloads/），安装时勾选 "Add Python to PATH"，然后重新运行本脚本。
:end
pause
