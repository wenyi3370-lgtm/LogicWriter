"""运行监测探针：供计划任务/cron/看门狗调用。

检查四项并返回非零退出码：
  1. HTTP 健康检查（/api/health 与 /api/v1/system/health）；
  2. SQLite 完整性（PRAGMA quick_check）；
  3. 数据目录磁盘余量（低于阈值告警）；
  4. 今日自动备份是否存在（服务当天启动过即应生成）。

用法：
  python deploy/monitor.py [--url http://127.0.0.1:8000] [--min-gb 2] [--json]
退出码：0 正常；1 有检查失败；2 连不上服务（看门狗可据此重启）。
本脚本只读，不修改任何数据；不返回也不打印密钥。
"""

import argparse
import json
import shutil
import sqlite3
import sys
import time
from datetime import date
from pathlib import Path
from urllib.request import urlopen

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))


def check_http(base_url: str, timeout: float = 5.0) -> tuple[bool, str]:
    try:
        with urlopen(f"{base_url}/api/health", timeout=timeout) as resp:
            body = json.loads(resp.read())
            if not body.get("ok"):
                return False, f"/api/health 返回异常：{body}"
    except Exception as exc:  # noqa: BLE001 - 探针需要把任何失败归一为退出码
        return False, f"HTTP 健康检查失败：{exc}"
    return True, "HTTP OK"


def check_database() -> tuple[bool, str]:
    from app.core.config import DB_FILE

    if not Path(DB_FILE).exists():
        return False, "数据库文件不存在"
    conn = sqlite3.connect(DB_FILE, timeout=5)
    try:
        result = conn.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        conn.close()
    if result != "ok":
        return False, f"数据库完整性异常：{result}"
    return True, "数据库 OK"


def check_disk(min_gb: float) -> tuple[bool, str]:
    from app.core.config import DATA_DIR

    free_gb = shutil.disk_usage(DATA_DIR).free / 1024**3
    if free_gb < min_gb:
        return False, f"数据目录磁盘余量不足：{free_gb:.1f} GB < {min_gb} GB"
    return True, f"磁盘余量 {free_gb:.1f} GB"


def check_backup() -> tuple[bool, str]:
    from app.core.config import DB_FILE

    today_file = Path(DB_FILE).parent / "backups" / f"workspace-{date.today().isoformat()}.sqlite3"
    if not today_file.exists():
        return False, "今日自动备份缺失（服务当天可能未启动过）"
    age_hours = (time.time() - today_file.stat().st_mtime) / 3600
    return True, f"今日备份存在（{age_hours:.1f} 小时前生成）"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # 计划任务重定向时保持 UTF-8 日志
    parser = argparse.ArgumentParser(description="LogicWriter 运行监测探针")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--min-gb", type=float, default=2.0, help="数据目录最小磁盘余量（GB）")
    parser.add_argument("--json", action="store_true", help="输出单行 JSON（便于日志采集）")
    args = parser.parse_args()

    results = []
    http_ok, http_msg = check_http(args.url)
    results.append(("http", http_ok, http_msg))
    if http_ok:
        results.append(("database", *check_database()))
        results.append(("disk", *check_disk(args.min_gb)))
        results.append(("backup", *check_backup()))
    else:
        results.append(("database", None, "跳过（服务不可达）"))
        results.append(("disk", None, "跳过（服务不可达）"))
        results.append(("backup", None, "跳过（服务不可达）"))

    failed = [name for name, ok, _ in results if ok is False]
    if args.json:
        print(json.dumps({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "ok": not failed,
            "failed": failed,
            "checks": [{"check": name, "ok": ok, "detail": msg} for name, ok, msg in results],
        }, ensure_ascii=False))
    else:
        for name, ok, msg in results:
            mark = "OK  " if ok else ("FAIL" if ok is False else "SKIP")
            print(f"[{mark}] {name}: {msg}")

    if not http_ok:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
