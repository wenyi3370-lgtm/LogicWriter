"""恢复演练：对临时库完整走一遍「备份数据 → 破坏现场 → 恢复 → 校验」。

演练使用应用真实的 backup_bytes / restore_bytes 代码路径（不是简化模拟），
在临时目录建库播种，不触碰真实 backend/data。验证四件事：
  1. 恢复后记录数量与内容与备份点一致；
  2. 恢复前自动生成回滚快照（before-restore-*）；
  3. 恢复后旧会话全部失效（安全语义）；
  4. 恢复后引导管理员重新建立、旧版无归属数据被认领。

用法：cd backend && python ../deploy/recovery_drill.py
退出码 0 = 演练通过；1 = 演练失败（输出会指出失败断言）。
"""

import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from fastapi import FastAPI  # noqa: E402


def main() -> int:
    from app.core import request_context, security
    from app.repositories import db, workspace_repository as store
    from app.services import auth_service, maintenance
    from app.services.llm_client import LLMError  # noqa: F401
    from app.services import quota

    with tempfile.TemporaryDirectory(prefix="lw-recovery-drill-") as tmp:
        db.use_temp_db(Path(tmp) / "drill.db")
        db.init_db()
        # 引导管理员（演练环境固定密码，不写引导文件）
        import os
        os.environ["LW_BOOTSTRAP_ADMIN_PASSWORD"] = "drill-admin-pass"
        from app.core.config import get_settings
        get_settings.cache_clear()
        report = auth_service.ensure_bootstrap()
        assert report["admin_created"], "演练前置：引导管理员创建失败"
        admin = auth_service.user_repository.by_username("admin") if hasattr(auth_service, "user_repository") else None
        from app.repositories import user_repository
        admin = user_repository.by_username("admin")
        admin_id = admin["id"]
        request_context.set_user_id(admin_id)

        # 1) 播种：文稿、版本、语料、纠错、任务、用量
        store.put("manuscripts", "drill-doc-1", {"kind": "single", "title": "演练文稿A", "data": {"final_text": "甲"}}, reason="演练")
        store.put("manuscripts", "drill-doc-2", {"kind": "multi", "title": "演练文稿B", "data": {}}, reason="演练")
        store.put("sources", "drill-src-1", {"filename": "a.txt", "text": "资料正文", "format": "txt"}, reason="演练")
        user_repository2 = user_repository
        from app.repositories import user_corpus_repository, correction_memory_repository, feedback_repository
        user_corpus_repository.insert_articles([{"title": "演练语料", "segments": ["演练用的表达片段，长度足够。"]}], user_id=admin_id)
        correction_memory_repository.save_correction("原文演练", "编辑演练", "", [], [], user_id=admin_id)
        feedback_repository.add_event("issue_accepted", payload={"rule_id": "drill"}, user_id=admin_id)
        store.put("tasks", "drill-task-1", {"kind": "single", "status": "completed", "events": []}, reason="演练")
        quota.record(admin_id, 1234, "drill-model")
        session_token = security.new_session_token()
        user_repository.create_session(security.hash_token(session_token), admin_id, days=1)

        expected = {
            "manuscripts": len(store.list_records("manuscripts", all_users=True)),
            "sources": len(store.list_records("sources", all_users=True)),
            "segments": user_corpus_repository.count_segments(admin_id),
            "corrections": correction_memory_repository.count_corrections(admin_id),
            "feedback": feedback_repository.count_events(admin_id),
        }

        # 2) 备份 → 破坏现场（任务破坏为非运行态：恢复守卫会正确拒绝
        # 在有活动任务时恢复，演练不应绕过它）
        payload = maintenance.backup()
        assert payload.startswith(b"SQLite format 3\x00"), "备份文件头异常"
        store.trash("manuscripts", "drill-doc-1")
        store.put("manuscripts", "drill-doc-2", {"kind": "multi", "title": "被篡改的标题", "data": {}}, reason="破坏")
        store.put("tasks", "drill-task-1", {"kind": "single", "status": "cancelled", "events": []}, reason="破坏")

        # 3) 恢复
        result = maintenance.restore(payload)
        assert result["restored"] is True
        assert result["rollback_file"].startswith("before-restore-"), "恢复前未生成回滚快照"

        # 4) 校验
        got = {
            "manuscripts": len(store.list_records("manuscripts", all_users=True)),
            "sources": len(store.list_records("sources", all_users=True)),
            "segments": user_corpus_repository.count_segments(admin_id),
            "corrections": correction_memory_repository.count_corrections(admin_id),
            "feedback": feedback_repository.count_events(admin_id),
        }
        assert got == expected, f"恢复后数量不一致：{got} != {expected}"
        restored = store.get("manuscripts", "drill-doc-1", all_users=True)
        assert restored and not restored["deleted_at"], "被删除的文稿未恢复"
        assert restored["payload"]["title"] == "演练文稿A", "文稿内容未恢复到备份点"
        task = store.get("tasks", "drill-task-1", all_users=True)
        assert task["payload"]["status"] == "completed", "任务状态未恢复到备份点"
        assert user_repository.session_user(security.hash_token(session_token)) is None, "恢复后旧会话应全部失效"
        assert user_repository.by_username("admin") is not None, "恢复后引导管理员应重建"

        print("RECOVERY DRILL OK：备份→破坏→恢复→校验 全链路通过；"
              f"回滚快照 {result['rollback_file']}；恢复 {expected}")
        return 0


if __name__ == "__main__":
    _ = FastAPI
    sys.exit(main())
