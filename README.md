# Vid2AI Desk · 视频素材与 AI 笔记工作台

[![CI](https://github.com/zsj-6/DouYin-Videos-downloads/actions/workflows/ci.yml/badge.svg)](https://github.com/zsj-6/DouYin-Videos-downloads/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-green.svg)](https://www.python.org/)

一个运行在本地的桌面 GUI + Web 工作台，用于将 **B站（Bilibili）/ 抖音（Douyin）长视频、播客与知识类视频** 下载或提取为结构化素材，自动按 **平台 / 作者 / 视频标题** 分门别类归档，并生成可直接喂给 AI（ChatGPT / Claude / Gemini / DeepSeek / Kimi / Obsidian）的 **Markdown 文稿**。

> **免责声明（请先阅读）**：本项目仅用于个人学习、研究、资料归档与 AI 辅助笔记整理，严禁用于任何商业传播、二次搬运或侵犯视频原作者版权与平台合法权益的行为。所有解析与下载行为均在用户本地环境由用户主动触发，请自觉遵守目标平台服务条款及所在地区法律法规。

---

## 核心特性

- **原生桌面 GUI（开箱即用）**：基于 `pywebview` 的独立桌面应用，支持一键生成 Windows 桌面快捷方式与无控制台窗口启动（`desktop_app.py`）。
- **零繁琐自动化**：
  - **粘贴即自动下载**：将 App 分享口令直接粘进输入框，自动提取链接、清洗参数、加入队列并清空输入框。
  - **剪贴板自动监听**：开启后在刷视频时点击“复制链接”，后台自动分类下载。
- **自动分门别类本地归档**：
  - 默认按 `<保存目录>/<平台(抖音/B站/其他)>/<作者>/<视频标题>/` 归档（支持自定义到你的 Obsidian 笔记库）。
  - 自动在根目录生成并维护 **`AI素材总目录.md`** 索引。
- **AI 友好文稿与多模板提示词**：
  - B站优先抓取外挂/AI 字幕并清洗滚动重复行，自动排除弹幕（`danmaku`）。
  - 抖音自动提取官方内容摘要（`chapter_abstract`）与带时间戳章节大纲（`chapter_list`）。
  - 内置多套 AI 提问模板（深度复盘、Obsidian 学习笔记、批判思考、3 分钟速览、自定义前缀），一键复制到剪贴板。
- **隐私安全、纯本地运行**：
  - 服务默认仅监听 `127.0.0.1`（切勿修改为 `0.0.0.0` 暴露到公网）。
  - 登录态 Cookie 仅保存在本地被 `.gitignore` 忽略的 `data/` 目录，不上传任何第三方服务器。

---

## 30 秒快速开始

### Windows 一键安装与启动（推荐）

1. 确保已安装 **Python 3.10+** 与 **FFmpeg**（未安装 FFmpeg 可在终端执行 `winget install Gyan.FFmpeg`）。
2. 克隆或下载本项目后，双击运行 **`setup.bat`**（会自动创建 `.venv`、安装依赖并在桌面创建 **`视频素材提取助手`** 快捷方式）。
3. 双击桌面上的 **`视频素材提取助手`** 快捷方式，或双击项目目录中的 **`一键启动-视频下载助手.bat`** 即可使用。

### 手动 / macOS / Linux 启动

```bash
git clone https://github.com/zsj-6/DouYin-Videos-downloads.git
cd DouYin-Videos-downloads
python -m venv .venv

# Windows: .venv\Scripts\activate
# macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt

# 启动桌面 GUI
python desktop_app.py

# 或以纯 Web 服务模式启动（浏览器访问 http://127.0.0.1:8765）
python app.py
```

---

## 登录态 / Cookie 配置说明

- **抖音**：由于抖音网页接口校验与登录态机制，首次使用时请在界面展开 **「Cookie 登录态设置」**，点击 **「打开浏览器获取抖音 Cookie」**，在弹出的真实 Edge/Chrome 窗口中由你本人完成页面加载、登录或验证后保存即可。工具不会也无法绕过任何平台人机验证。
- **B站**：公开视频可直接下载；如需获取 1080P+ 高画质或部分 UP 主的 AI 字幕，可通过内置浏览器按钮获取 Cookie 或上传浏览器扩展导出的 Netscape 格式 `cookies.txt`。

---

## Roadmap

- [ ] 可选本地离线语音转逐字稿插件（Faster-Whisper，按需安装）
- [ ] 可选直连大模型 API 自动生成双栏总结笔记（OpenAI 兼容接口，用户自填 Key）
- [ ] GitHub Actions 自动打包 Windows 免安装便携版 Release

---

## 版权与贡献

欢迎阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 了解开发与合规规范。本项目基于 [MIT License](LICENSE) 开源。
