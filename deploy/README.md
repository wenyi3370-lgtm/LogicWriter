# 部署与运维手册（小范围多人内测）

> 适用版本：多用户内测版。单体 FastAPI + SQLite，单进程运行。
> 所有脚本在本机验证过（见各节「已验证」）。真实域名/证书/NAS 路径按需替换。

## 1. 部署形态与前提

- **进程模型**：单进程 uvicorn（`app.main:app`），监听 127.0.0.1:8000，
  反向代理终止 TLS 对外服务。**不要配置 workers>1**——限流窗口、任务
  执行器、LLM 并发信号量都是进程内存态。
- **数据**：全部在 `backend/data/`（SQLite 库、每日备份、日志、语料与
  skill 文件）。迁移服务器 = 复制整个 `backend/data` 目录。
- **配置**：`backend/.env`（不入 git）；密钥只放这里或系统环境变量。

首次部署步骤（Windows 本机/内网服务器）：

1. 安装 Python 3.10+，把整个项目目录放到目标机器；
2. 双击 `run.bat`（首次会建 venv、装依赖、备份既有库、启动并打开浏览器）；
3. 首次启动自动创建管理员：密码取 `LW_BOOTSTRAP_ADMIN_PASSWORD`，未配置时
   随机生成写入 `backend/data/bootstrap_admin.txt`——**登录后立即改密并
   删除该文件**；
4. 在「写作偏好 → 用户管理」为内测用户建号。

## 2. HTTPS 与反向代理

- **Linux/公网**：nginx 终止 TLS，配置样例见 `deploy/nginx-logicwriter.conf.example`
  （含 SSE 必需的 `proxy_buffering off` 与 12MB 上传余量）。证书用 certbot：
  `certbot --nginx -d writing.example.com`（自动续期）。
- **Windows 内网**：可用 Caddy（单二进制、自动证书）反代 8000 端口，或
  IIS ARR。无论哪种：务必关闭代理缓冲（SSE 流式输出会被攒包）。
- Cookie 安全：登录 Cookie 的 `Secure` 标志按请求协议自动设置；反代终止
  TLS 时应用依赖 `X-Forwarded-Proto`——`Start-LogicWriter.ps1` 已带
  `--proxy-headers --forwarded-allow-ips 127.0.0.1`（仅信任本机反代）。
- 应用自身仍监听 127.0.0.1：不要用 `--host 0.0.0.0` 把应用直接暴露。
- **已本地实测（2026-10-24）**：① 自签证书（`deploy/certs/`，已 gitignore）
  + uvicorn TLS 直连——HTTPS 健康检查、登录 Cookie 带 `Secure`、SSE 流式
  写作（plan/final 事件完整）、页面加载全部通过；② 代理头场景——带
  `X-Forwarded-Proto: https` 时 Cookie 带 Secure、纯 HTTP 不带（内网可用性
  兼顾）。**尚未验证**：真实域名 + Let's Encrypt 的签发续期，公网访问。

## 3. 进程守护

- **单实例锁（强制）**：应用启动时对数据库所在目录的
  `data/.runtime/logicwriter.lock` 加进程锁，第二个实例会启动失败并提示
  「已有 LogicWriter 实例在运行」——限流、任务与模型并发约束由此强制为
  单进程（2026-10-24 实测：服务运行中启动第二实例被拒绝；测试/浏览器
  验收的临时库不受影响，锁跟随数据库目录）。
- **看门狗 `deploy/watchdog.ps1`（已实测）**：周期运行 monitor 探针，
  服务不可达时调用 `Start-LogicWriter.ps1` 拉起；1 小时内最多重启 5 次
  （防崩溃循环）。支持常驻与单次两种模式：
  ```powershell
  # 常驻（开机自启，内部每 60 秒检查一次）
  schtasks /Create /TN "LogicWriter 看门狗" /SC ONSTART /RU SYSTEM ^
    /TR "powershell -NoProfile -ExecutionPolicy Bypass -File D:\LogicWriter\deploy\watchdog.ps1"
  # 或计划任务每 5 分钟触发一次单次检查
  schtasks /Create /TN "LogicWriter 看门狗" /SC MINUTE /MO 5 /RU SYSTEM ^
    /TR "powershell -NoProfile -ExecutionPolicy Bypass -File D:\LogicWriter\deploy\watchdog.ps1 -Once"
  ```
  2026-10-24 实测：冷启动拉起与「杀进程后重新拉起」两个循环均通过；
  日志在 `backend/data/logs/watchdog.log`。
- **Windows（开机启动，配合看门狗）**：
  ```powershell
  schtasks /Create /TN "LogicWriter" /SC ONSTART /RU SYSTEM ^
    /TR "powershell -NoProfile -ExecutionPolicy Bypass -File D:\LogicWriter\Start-LogicWriter.ps1 -NoBrowser"
  ```
  `Start-LogicWriter.ps1` 自带幂等（已在运行则直接返回）与端口占用检测。
  需要更强守护时用 NSSM：`nssm install LogicWriter <venv>\Scripts\python.exe
  -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers
  --forwarded-allow-ips 127.0.0.1`，工作目录设为 `backend`，退出动作 restart
  （NSSM 路线未实测，本机验证走的是看门狗）。
- **Linux**：`deploy/logicwriter.service`（systemd，Restart=on-failure）。

## 4. 运行监测

- `deploy/monitor.py`：HTTP 健康、SQLite `quick_check`、磁盘余量、今日备份
  四项检查；退出码 0/1/2（2 = 服务不可达，看门狗可据此重启）。
  ```powershell
  schtasks /Create /TN "LogicWriter 监测" /SC MINUTE /MO 5 ^
    /TR "python D:\LogicWriter\deploy\monitor.py --json >> D:\LogicWriter\backend\data\logs\monitor.log"
  ```
- **已验证**（2026-10-24，本机）：对运行中的测试服务执行四项全 OK；
  服务停止时正确返回退出码 2。

## 5. 备份与异机备份

- 应用内建：每日启动自动备份（`backend/data/backups/workspace-<日期>.sqlite3`）、
  升级前自动备份、恢复前自动再备份；写作偏好页可随时下载完整备份
  （管理员限定）。
- 异机备份：`deploy/offsite_backup.ps1`（Windows 计划任务）或
  `deploy/offsite_backup.sh`（cron + rsync），把每日备份复制到 NAS/另一台
  机器并按份数清理。**备份文件包含全部用户材料，异机存放位置由使用者
  管控访问权限**。
- 注意：备份是 SQLite 全库文件，恢复走「校验→暂存列升级→覆盖→迁移→
  清会话」的应用内流程（见 §6），不要直接覆盖生产库文件。

## 6. 恢复与恢复演练

- **恢复演练**（可重复，全自动化）：
  ```bash
  cd backend && python ../deploy/recovery_drill.py
  ```
  在临时库上完整走「播种数据 → backup_bytes → 破坏现场 → restore_bytes →
  校验数量/内容/回滚快照/会话失效/管理员重建」。
  **已验证**（2026-10-24）：全链路通过；恢复守卫在有活动任务时正确拒绝恢复。
- **真实恢复**：管理员登录 → 写作偏好 → 恢复备份（选择 .sqlite3 文件）。
  恢复期间拒绝新的写作任务；恢复后所有人重新登录；旧版（无归属列）备份
  自动补列并把数据认领给引导管理员。

## 7. 升级与回滚

升级流程（已内建到启动脚本）：

1. `git pull`（或替换代码目录）；
2. `run.bat`：依赖指纹变化时自动 `pip install`；安装前自动备份当前库；
   失败则启动中止、原库不动；
3. 打开页面确认版本与健康检查。

回滚（升级后发现问题）：

```powershell
# Windows：停服务 → 用最近升级前备份恢复 → 重启 → 健康检查
powershell -NoProfile -ExecutionPolicy Bypass -File deploy\rollback.ps1
# 可指定备份： -BackupFile backend\data\backups\workspace-2026-10-24.sqlite3
```

Linux 用 `deploy/rollback.sh`（systemd）。回滚脚本走应用内 `restore_bytes`
（完整性与结构校验、恢复前再留快照），不是裸文件覆盖。
**已验证**：restore 路径被恢复演练覆盖（同一条代码路径）。

## 8. 并发测试结论与任务队列决策

压测脚本：`backend/tools/load_test.py`（隔离服务器 + 真实 HTTP/SQLite，
LLM 关闭；每用户独立会话）。

**2026-10-24 本机实测**（模板路径，含登录/任务/轮询/保存/列表全链路）：

| 规模 | 结果 |
| --- | --- |
| 8 并发用户 × 2 轮 | 零错误；任务创建 p95≈370ms、保存 p95≈200ms、总耗时 5.9s |
| 16 并发用户 × 2 轮 | 零错误；32 次任务提交中 16 次被并发闸门（8 个活动任务）背压拒绝后由前端提示稍候；登录 p95≈1s（pbkdf2 代价，CPU 串行） |
| 数据库 | WAL 模式，全程无锁冲突、无 5xx |

**决策：不引入独立任务队列（Celery/Redis 等）**。理由：内测规模（≤10 人）
下进程内 ThreadPoolExecutor + LLM 并发信号量已把等待控制在秒级；引入
队列需要新增 broker 进程与运维面，复杂度收益不成比例。**重审条件**
（满足其一开始即重审）：真实模型启用后生成任务 p95 > 10 秒且用户可感
排队；或出现 SQLite 锁冲突/5xx；或内测人数超过 20。

已同步的容量参数：任务执行器 4 线程、并发闸门 8（`MAX_ACTIVE_TASKS`）、
LLM 并发信号量 `LW_LLM_MAX_CONCURRENCY=2`（默认）。登录接口按
`LW_RATE_LIMIT_AUTH`（10 次/分钟/用户名+IP）限流——批量建号请走管理
界面分批进行。

## 9. 故障排查速查

| 现象 | 处置 |
| --- | --- |
| 启动报「已有 LogicWriter 实例在运行」 | 单实例锁生效：确实已有服务在跑（访问 8000 端口即可）；若确认旧进程已退出仍报错，删除 `backend/data/.runtime/logicwriter.lock` 再启动 |
| 页面要求登录但密码丢失 | 管理员可在用户管理重置密码；管理员本人丢失用另一管理员或 `LW_BOOTSTRAP_ADMIN_PASSWORD` 重建（删 users 行需手工操作，联系维护者） |
| 429 rate_limited | 触发了每用户限流；默认 api 600/分、写作 30/分、登录 10/分，可在 .env 调整 |
| 生成任务一直排队 | 查 `GET /api/v1/system/diagnostics`（管理员）的 active_tasks；LLM 并发上限为 2，属预期 |
| 恢复备份被拒 | 备份损坏（完整性校验失败）或有活动任务；原数据未变，处理后再试 |
| 服务起不来 | 看 `backend/data/logs/server-error.log`；端口占用与单实例锁会被明确报告 |
