@echo off
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未找到 python，请确认已安装并加入 PATH
    pause
    exit /b 1
)

echo [启动] QQ 机器人 nwpu-help ...
set PYTHONIOENCODING=utf-8
python -u main.py
pause
