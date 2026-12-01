#!/usr/bin/env bash
# 异机备份（Linux cron 用）：同步每日备份到远端路径并按保留份数清理。
# crontab 示例（每天 03:00）：
#   0 3 * * * /opt/logicwriter/deploy/offsite_backup.sh >> /var/log/logicwriter-offsite.log 2>&1
set -euo pipefail

DESTINATION="${1:-/mnt/nas/backup/logicwriter}"   # 异机目标目录
KEEP="${2:-30}"                                   # 保留份数
SOURCE="$(cd "$(dirname "$0")/../backend/data/backups" && pwd)"
STAMP="$(date +%Y%m%d-%H%M%S)"

mkdir -p "$DESTINATION"
# 优先 rsync（增量、可校验）；无 rsync 时退化为 cp
if command -v rsync >/dev/null 2>&1; then
    rsync -a --include='workspace-*.sqlite3' --exclude='*' "$SOURCE/" "$DESTINATION/"
else
    find "$SOURCE" -name 'workspace-*.sqlite3' -mtime -1 \
        -exec cp {} "$DESTINATION/$STAMP-$(basename {})" \;
fi
ls -1 "$DESTINATION" | grep -- '-workspace-' | sort | head -n -"$KEEP" |
    while read -r old; do rm -f "$DESTINATION/$old"; done
echo "异机备份完成：$DESTINATION"
