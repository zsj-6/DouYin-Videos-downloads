@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动视频素材提取助手（B站 / 抖音 -> AI 总结工作台）...
python app.py
if errorlevel 1 (
    echo.
    echo 启动失败，请检查是否已安装依赖：pip install -r requirements.txt
    pause
)
