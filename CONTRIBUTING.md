# Contributing to Vid2AI Desk

感谢你对 **Vid2AI Desk** 的关注与贡献！

## 开发环境

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pip install httpx  # 运行 FastAPI TestClient 单元测试需要
python -m unittest discover -s tests -v
```

## 合规与设计红线（请务必遵守）

为确保项目长期健康发展，本仓库**不接受**以下类型的 PR 或功能：
- 绕过 DRM、付费墙、会员权限校验的代码；
- 逆向或破解平台加密签名参数（如 `a_bogus` 等）或自动破解/绕过验证码（CAPTCHA）的逻辑；
- 面向全站、用户主页、评论区的批量自动化爬虫或高并发请求工具。

## 代码规范

- Windows 下读写文本文件请显式指定 `encoding="utf-8"`。
- 修改核心逻辑时，请在 [tests/test_core.py](tests/test_core.py) 中补充对应单元测试（使用临时目录和 mock，不要写入真实 `data/` 或 `downloads/`）。
- 提交 PR 前请确保 `python -m unittest discover -s tests -v` 全部通过，且 `git status` 中不包含任何隐私 Cookie 或测试媒体文件。
