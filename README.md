# LogicWriter

把公开资料或本地文档写成能逐句核对原文的稿件。面向公共管理与数字治理写作，支持资料确认、知识库受控写作和 Word 交付。

| 可以体验 | 入口 |
| --- | --- |
| 完整演示 | [录屏、示例 Word 和复现步骤](docs/portfolio/DEMO.md) |
| 产品设计 | [项目案例与关键取舍](docs/portfolio/README.md) |
| 真实模型对比 | [36 条配对测评、失败样本与复跑命令](docs/portfolio/EVALUATION.md) |
| 质量迭代 | [三个失败案例的复现、修复和复测](docs/portfolio/BADCASES.md) |
| 平台资料 | [五个平台的原文副本导入、题录实测与直连条件](docs/PLATFORM_SOURCES.md) |
| 长文与试用 | [公开政策五章测评](docs/portfolio/LONGFORM.md) · [试用任务和准备方式](docs/portfolio/BETA_TRIAL.md) |

## 本地启动

需要 Python 3.13。下面的演示服务只监听本机，使用临时数据库，不调用模型。

```text
python -m venv .venv
```

先激活虚拟环境。在 Windows PowerShell 执行 `.venv\Scripts\Activate.ps1`，在 macOS 和 Linux 执行 `source .venv/bin/activate`。

```text
python -m pip install -r backend/requirements.txt
python backend/tools/serve_frontend_test.py
```

打开 [本机演示](http://127.0.0.1:8915)。用隔离测试账号 `tester` 登录，口令为 `tester-pass-1`。下载[演示材料](docs/portfolio/demo-material.txt)，按演示说明操作。

常规本机启动可在 Windows 使用 `run.bat`，或在 `backend` 目录运行 `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`。按 `backend/.env.example` 配置自己的模型连接。检索及候选确认说明见[资料获取指南](docs/RESEARCH_SOURCES.md)。

## 验证

```text
python -m pip install -r backend/requirements-dev.txt
python -m pytest backend/tests
node frontend/tests/render.test.mjs
```

这是作品集发布快照，包含应用、公开合成样例及评测输出。运行数据保存在使用者本机。应用中的资料确认用于确定写作依据，来源核对按具体稿件执行。
