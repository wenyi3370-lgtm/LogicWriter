#!/usr/bin/env bash
# 升级回滚（Linux）：停止服务 → 用升级前备份恢复数据库 → 重启服务。
# 前提：升级前手工（或 CI 脚本）执行过 maintenance.py --backup。
# 用法：sudo deploy/rollback.sh [备份文件]
set -euo pipefail

BACKEND="$(cd "$(dirname "$0")/../backend" && pwd)"
BACKUPS="$BACKEND/data/backups"
BACKUP_FILE="${1:-}"
PYTHON="$BACKEND/.venv/bin/python"

# 1) 停止服务
systemctl stop logicwriter

# 2) 选择备份文件
if [ -z "$BACKUP_FILE" ]; then
    BACKUP_FILE="$(ls -1t "$BACKUPS"/workspace-*.sqlite3 2>/dev/null | head -n1 || true)"
fi
[ -n "$BACKUP_FILE" ] && [ -f "$BACKUP_FILE" ] || { echo "找不到可用备份：$BACKUPS" >&2; exit 1; }
echo "使用备份：$BACKUP_FILE"

# 3) 恢复（restore_bytes 自带完整性校验与恢复前再备份）
"$PYTHON" - "$BACKUP_FILE" <<'PYEOF'
import sys
from pathlib import Path
backend = Path("/opt/logicwriter/backend")  # 按实际部署路径修改
sys.path.insert(0, str(backend))
from app.services import maintenance
result = maintenance.restore(Path(sys.argv[1]).read_bytes())
print("restored:", result)
PYEOF

# 4) 重启并健康检查
systemctl start logicwriter
for attempt in $(seq 1 30); do
    if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
        echo "回滚完成，服务已就绪。"
        exit 0
    fi
    sleep 1
done
echo "重启后健康检查未通过，请查看 journalctl -u logicwriter" >&2
exit 1
