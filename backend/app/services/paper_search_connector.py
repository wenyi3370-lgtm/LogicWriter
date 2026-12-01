"""Isolated optional MCP runtime, with no shared account environment."""
import json
import os
import subprocess
from pathlib import Path

from app.core.config import PROJECT_ROOT, BACKEND_DIR

REVISION = "e3d70462c17e450f3d5fefdc98e66d5b1a5a82ba"


def runtime() -> Path:
    return PROJECT_ROOT / ".local-tools" / "paper-search" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def installed() -> bool:
    return runtime().is_file()


def call(tool: str, arguments: dict) -> dict | list:
    if tool not in {"search_crossref", "get_crossref_work", "search_openalex", "get_openalex_work"}:
        raise ValueError("未开放该 MCP 工具。")
    if not installed():
        raise ValueError("paper-search-mcp 隔离环境未安装，请运行本地安装工具。")
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        result = subprocess.run([str(runtime()), str(BACKEND_DIR / "tools" / "paper_search_bridge.py")],
                                input=json.dumps({"tool": tool, "arguments": arguments}, ensure_ascii=False).encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45, **flags)
        data = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise ValueError("MCP 读取失败或超时，没有取得请求资料。") from None
    if not data.get("ok"):
        raise ValueError("MCP 初始化或上游资料查询失败，可改用直接 REST 来源。")
    return data["data"]
