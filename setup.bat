@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ==================================================
echo   Vid2AI Desk - 一键环境初始化脚本
echo ==================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.10+ 并勾选 "Add Python to PATH"。
    pause
    exit /b 1
)

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo [1/4] 正在创建独立虚拟环境 .venv ...
    python -m venv "%~dp0.venv"
    if errorlevel 1 (
        echo [错误] 创建虚拟环境失败。
        pause
        exit /b 1
    )
) else (
    echo [1/4] 已存在虚拟环境 .venv，跳过创建。
)

echo [2/4] 正在安装依赖包...
"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip
"%~dp0.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络或 pip 源配置。
    pause
    exit /b 1
)

echo [3/4] 检查 FFmpeg ...
where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo [提示] 系统 PATH 中未检测到 FFmpeg（MP3 音频提取与高清音视频合并需要它）。
    echo        Windows 可在终端运行一键安装： winget install Gyan.FFmpeg
    echo        也可设置环境变量 FFMPEG_PATH 或将 ffmpeg.exe 放到本目录 bin\ 下。
) else (
    echo        已检测到 FFmpeg。
)

echo [4/4] 正在生成桌面快捷方式...
"%~dp0.venv\Scripts\python.exe" "%~dp0scripts\create_desktop_shortcut.py"

echo.
echo 初始化完成！现在可以双击桌面上的「视频素材提取助手」快捷方式，或运行 一键启动-视频下载助手.bat。
pause
