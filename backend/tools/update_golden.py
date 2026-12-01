"""再生成 golden 快照。行为变化确认为预期后运行：

    cd backend && python tools/update_golden.py

提交时在说明里写明变化原因。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.golden_cases import build_outputs, dump_json  # noqa: E402

GOLDEN_FILE = Path(__file__).resolve().parents[1] / "tests" / "golden" / "pipeline_snapshot.json"


def main() -> int:
    GOLDEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_FILE.write_text(dump_json(build_outputs()), encoding="utf-8")
    print(f"已更新快照：{GOLDEN_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
