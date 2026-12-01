"""小范围并发压测：回答「内测规模是否需要独立任务队列」。

方法：在隔离测试服务器上创建 N 个成员账号，模拟每个用户同时执行真实
用户路径——登录 → 提交模板生成任务 → 轮询任务 → 保存文稿 → 读文稿列表。
每个用户持有独立 Cookie 罐（模拟真实多浏览器）；全部走真实 HTTP 与真实
SQLite，LLM 关闭（测的是服务侧吞吐，不是模型）。

用法：
  1. cd backend && LW_TEST_PORT=8930 python tools/serve_frontend_test.py &
  2. python tools/load_test.py --url http://127.0.0.1:8930 --users 8 --rounds 2
输出 p50/p95 延迟与错误数；退出码 0 表示无错误。

判读（写入 deploy/README.md）：模板路径下任务执行 <0.3 秒、SQLite WAL
在数十并发读写下无锁冲突时，进程内 ThreadPoolExecutor 足够，不引入
独立任务队列；触发重审的条件是真实模型启用后出现任务排队不可接受
（p95 > 10 秒）或 5xx/锁错误。
"""

import argparse
import asyncio
import statistics
import sys
import time
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

RUN_NONCE = "000000"


async def one_user(base_url: str, index: int, rounds: int, latencies: list, errors: list):
    username = f"load-{index:02d}"
    password = "load-pass-1234"
    # 每个用户独立的 Cookie 罐：会话互不覆盖（模拟真实多浏览器）
    async with httpx.AsyncClient(base_url=base_url, timeout=60, trust_env=False) as session:
        try:
            # 先直接登录（账号可能来自上一轮压测）；仅当无账号时走管理员建号，
            # 避免爆发式登录触发登录限流（10 次/分钟，设计行为）。
            t0 = time.perf_counter()
            res = await session.post("/api/v1/auth/login", json={"username": username, "password": password})
            if res.status_code == 401:
                async with httpx.AsyncClient(base_url=base_url, timeout=60, trust_env=False) as admin:
                    await admin.post("/api/v1/auth/login", json={"username": "tester", "password": "tester-pass-1"})
                    created = await admin.post("/api/v1/auth/register",
                                               json={"username": username, "password": password, "role": "member"})
                    if created.status_code not in (200, 400):
                        errors.append(f"register {username}: HTTP {created.status_code}")
                res = await session.post("/api/v1/auth/login", json={"username": username, "password": password})
            latencies["login"].append(time.perf_counter() - t0)
            if res.status_code != 200:
                errors.append(f"login {username}: HTTP {res.status_code}")
                return

            for round_index in range(rounds):
                t0 = time.perf_counter()
                res = await session.post("/api/v1/tasks", json={
                    "kind": "single",
                    "payload": {"topic": f"并发压测主题-{index}-{round_index}", "section": "results",
                                "domain": "general_academic", "facts": f"样本共{3000 + index}条。",
                                "negative_constraints": [], "document_type": "academic_paper"}})
                latencies["task_create"].append(time.perf_counter() - t0)
                if res.status_code == 400 and "已有多个写作任务" in res.text:
                    # 服务端并发闸门：如实记录为背压信号，不算错误
                    latencies.setdefault("task_gate_rejected", []).append(0)
                    continue
                if res.status_code != 200:
                    errors.append(f"task create {username}: HTTP {res.status_code} {res.text[:80]}")
                    continue
                task_id = res.json()["id"]

                # 轮询任务到完成（模板路径亚秒完成；上限 30 秒兜底）
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    state = await session.get(f"/api/v1/tasks/{task_id}")
                    if state.status_code != 200:
                        errors.append(f"task poll {username}: HTTP {state.status_code}")
                        break
                    if state.json()["status"] in {"completed", "failed", "cancelled"}:
                        break
                    await asyncio.sleep(0.05)

                t0 = time.perf_counter()
                res = await session.put(f"/api/v1/manuscripts/load-{RUN_NONCE}-doc-{index}-{round_index}",
                                        json={"payload": {"kind": "single", "title": f"压测文稿-{RUN_NONCE}-{index}-{round_index}",
                                                          "data": {"final_text": "并发压测正文。"}},
                                              "expected_revision": 0})
                latencies["manuscript_save"].append(time.perf_counter() - t0)
                if res.status_code != 200:
                    errors.append(f"manuscript save {username}: HTTP {res.status_code}")

                res = await session.get("/api/v1/manuscripts")
                if res.status_code != 200:
                    errors.append(f"manuscript list {username}: HTTP {res.status_code}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"user {username}: {type(exc).__name__}: {exc}")


async def main() -> int:
    parser = argparse.ArgumentParser(description="LogicWriter 小范围并发压测")
    parser.add_argument("--url", default="http://127.0.0.1:8930")
    parser.add_argument("--users", type=int, default=8)
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    global RUN_NONCE
    RUN_NONCE = str(int(time.time()))[-6:]

    latencies: dict[str, list] = {"login": [], "task_create": [], "manuscript_save": [], "login_admin": []}
    errors: list[str] = []
    started = time.perf_counter()
    await asyncio.gather(*(one_user(args.url, i, args.rounds, latencies, errors) for i in range(args.users)))
    elapsed = time.perf_counter() - started

    def pct(values, p):
        if not values:
            return float("nan")
        ordered = sorted(values)
        return ordered[min(len(ordered) - 1, int(len(ordered) * p))]

    print(f"用户数={args.users} 轮次={args.rounds} 总耗时={elapsed:.1f}s")
    for name, values in latencies.items():
        if name == "task_gate_rejected":
            print(f"  {name:16s} n={len(values):4d}（服务端并发闸门拒绝，属预期背压）")
        elif values:
            print(f"  {name:16s} n={len(values):4d}  p50={statistics.median(values)*1000:7.1f}ms  "
                  f"p95={pct(values, 0.95)*1000:7.1f}ms  max={max(values)*1000:7.1f}ms")
    if errors:
        print(f"错误 {len(errors)} 条：")
        for line in errors[:10]:
            print("  -", line)
        return 1
    print("无错误。")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
