"""Local maintenance CLI. Safe metadata only, no model requests or credentials."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.repositories import backup_repository, db


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--backup', action='store_true')
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--diagnose', action='store_true')
    args = parser.parse_args()
    if args.backup and db.DB_FILE.exists():
        folder = db.DB_FILE.parent / 'backups'
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / ('before-upgrade-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.sqlite3')
        target.write_bytes(backup_repository.backup_bytes())
        print('Backup saved: ' + target.name)
    if args.prepare or args.diagnose:
        db.init_db()
    if args.diagnose:
        from app.services import llm_writer, maintenance
        print(json.dumps({'llm': llm_writer.status(), **maintenance.diagnostics()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
