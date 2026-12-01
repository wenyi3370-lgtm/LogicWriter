"""运行评测并打印摘要（报告 JSON 落到 evals/reports/）。

    cd backend && python tools/run_eval.py [--limit 30] [--use-llm] [--out path]

- 默认 LLM 关闭：确定性基线，报告可复现；
- --use-llm：跟随 LW_LLM_* 配置调用模型，用于模型/提示词横向对比；
- 报告不设门禁：质量变化由人工对照历史报告判断（LLM 输出不稳定）。
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals import runner  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="LogicWriter 评测运行器")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 条用例")
    parser.add_argument("--use-llm", action="store_true", help="跟随 LW_LLM_* 配置调用模型")
    parser.add_argument("--out", type=str, default=None, help="报告输出路径")
    args = parser.parse_args()
    # Do not let a developer's enabled .env silently turn the default benchmark
    # into hundreds of paid calls. Opt-in changes the actual pipeline settings.
    os.environ['LW_LLM_ENABLED'] = 'true' if args.use_llm else 'false'
    from app.core import request_context
    from app.core.config import get_settings
    from app.services.llm_writer import reset_client

    # 评测走独立工具身份：语料检索/纠错偏好按该身份隔离，不触碰真实用户数据。
    request_context.set_user_id("__tools__")
    get_settings.cache_clear()
    reset_client()

    report = runner.run_eval(
        limit=args.limit,
        use_llm=args.use_llm,
        out_path=Path(args.out) if args.out else None,
    )
    print(runner.summarize(report))
    return 0 if report["error_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
