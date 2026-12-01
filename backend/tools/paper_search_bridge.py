"""One bounded stdio MCP transaction. Run with the isolated connector Python."""
import asyncio
import json
import os
import sys
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ALLOWED = {"search_crossref", "get_crossref_work", "search_openalex", "get_openalex_work"}


async def invoke(request):
    tool = request.get("tool", "")
    if tool not in ALLOWED:
        raise ValueError("Tool is not in the read-only allowlist")
    entry = Path(sys.executable).with_name("paper-search-mcp.exe" if os.name == "nt" else "paper-search-mcp")
    names = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR"}
    env = {k: v for k, v in os.environ.items() if k.upper() in names}
    env.update(MCP_TRANSPORT="stdio", PYTHONIOENCODING="utf-8")
    with anyio.fail_after(35):
        async with stdio_client(StdioServerParameters(command=str(entry), env=env)) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                listed = await session.list_tools()
                available = {t.name for t in listed.tools}
                if tool not in available:
                    raise ValueError("Requested read tool unavailable")
                result = await session.call_tool(tool, request.get("arguments", {}))
                if result.isError:
                    raise ValueError("MCP upstream read failed")
                data = result.structuredContent
                if data is None:
                    data = json.loads("".join(c.text for c in result.content if c.type == "text"))
                if isinstance(data, dict) and set(data) == {"result"}:
                    data = data["result"]
                return {"ok": True, "protocol": "MCP", "tools": sorted(available & ALLOWED), "data": data}


if __name__ == "__main__":
    try:
        answer = asyncio.run(invoke(json.load(sys.stdin)))
    except Exception:
        answer = {"ok": False, "code": "mcp_read_failed", "message": "MCP initialization or upstream read failed"}
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode("utf-8"))
