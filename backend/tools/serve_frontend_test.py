"""Serve the real frontend against an isolated SQLite database for browser tests.

Run from backend: python tools/serve_frontend_test.py
Then: node frontend/tests/workspace.browser.cjs (from the project root).
No live model calls or writes to the user's database are permitted here.
"""

import os
import sys
import tempfile
from pathlib import Path

import uvicorn


def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ["LW_LLM_ENABLED"] = "false"
    # Browser suites exercise generation, parsing and tasks in rapid succession;
    # keep both buckets out of the way for the isolated test server.
    os.environ.setdefault("LW_RATE_LIMIT_API", "1200")
    os.environ.setdefault("LW_RATE_LIMIT_WRITE", "120")
    from app.core.config import get_settings
    from app.repositories import db

    get_settings.cache_clear()
    with tempfile.TemporaryDirectory(prefix="logicwriter-browser-") as directory:
        db.use_temp_db(Path(directory) / "browser.db")
        from app.main import app

        # Browser suites log in as this seeded admin account.
        from app.core import security
        from app.repositories import user_repository

        if not user_repository.by_username("tester"):
            user_repository.create_user(
                "u-e2e-tester", "tester", security.hash_password("tester-pass-1"), "admin", None
            )

        @app.get("/__frontend_test_session", include_in_schema=False)
        def test_session() -> dict:
            return {"isolated": True, "llm_enabled": False, "tls": bool(os.getenv("LW_TEST_TLS_CERT"))}

        # TLS 直连与代理头场景（HTTPS/反代部署实测用，见 deploy/README.md §2）
        tls_cert = os.getenv("LW_TEST_TLS_CERT")
        tls_key = os.getenv("LW_TEST_TLS_KEY")
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=int(os.getenv("LW_TEST_PORT", "8915")),
            log_level=os.getenv("LW_TEST_LOG_LEVEL", "warning"),
            ssl_certfile=tls_cert or None,
            ssl_keyfile=tls_key or None,
            proxy_headers=bool(os.getenv("LW_TEST_PROXY_HEADERS")),
            forwarded_allow_ips=os.getenv("LW_TEST_PROXY_HEADERS") or None,
        )


if __name__ == "__main__":
    main()
