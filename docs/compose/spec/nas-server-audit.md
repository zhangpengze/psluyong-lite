---
feature: nas-server-audit
status: delivered
updated: 2026-12-27
source: https://github.com/zhangpengze/psluyong-lite/pull/1
---

# NAS 部署代码全面审计

## Report

**What was built** — 对当前 HEAD（8d54c7f）镜像内一切（`server/`、`bot/`、`core/`、
镜像内运维脚本）+ 部署配置（两份 Dockerfile/compose、`.env.example`、preflight、
打包脚本）+ 与 `docs/DEPLOY.md` 一致性，按七个维度（安全 / 正确性与健壮性 /
部署配置一致性 / 性能与代码健康 / 运维告警与可观测性 / 测试覆盖缺口 /
数据链路口径）完成全面审计。结论：**P0 无、P1 一条、P2 十六条、P3 若干**；
核心发现是「告警链路文档全套、代码为零」。全部发现经独立 reviewer 逐条抽查属实，
审查通过（Spec 合规 / 正确性 / 代码库一致性 三段均 PASS，无 critical）。

基线（2026-12-27 于本工作区实跑）：

- `pytest tests -q` → **PASS**：1142 passed, 1 skipped（1 条 GBK 解码线程警告，环境性）
- `ruff check .` → **PASS**：All checks passed
- `scripts/preflight_check.py` → **ENV-FAIL**（退出码 1）：5 通过 / 2 不通过 / 2 需人工；
  两项不通过均为新工作区环境（无备份文件、未配 `IMAGES_MIRROR_DIR`），非代码缺陷；
  NAS 现场是否通过需在部署机复跑
- 独立 reviewer（general-1）抽查 P1×1、P2×5、P3×2 共 8 条发现 + 反向核验 2 条
  「已核对无问题」→ 全部属实，无过度声称

### P0（阻断）

无。

### P1（高，建议下轮修复）

**N1. 告警链路：文档全套、代码为零**（维度 3 + 维度 5 独立交叉确认；新发现）
- 位置：`docs/DEPLOY.md:173-205、594-625`（§3.4、§三.2/§三.4）、`scripts/package_nas.py:66`、`scripts/preflight_check.py:281`
- 证据：DEPLOY 教人配置 `ALERT_WEBHOOK_URL/ALERT_WEBHOOK_TYPE/ALERT_ON_OPS_FAILURE/ALERT_ON_FAILURE/ALERT_MIN_INTERVAL_S/REPORT_SENDER` 并声称写 `data/logs/ops-alerts.jsonl`；但 `server/`、`bot/` 全仓 grep 无任何 HTTP 出站与 `ALERT_` 实现，`server/app/config.py` 仅读 `DISK_ALERT_GB`，`.env.example` 无这些键，`ops-alerts.jsonl` 无写入代码；README.md:296 与 `deploy/nas/docker-compose.yml:3-4` 反而明说「无任何出站通道」。reviewer 用 `git show 807851b` 确认该提交删除了 `bot/ops_webhook.py`、`bot/report_alert.py`，OPEN-DECISIONS 无记录。
- 影响：运维照文档配键会以为告警已送达；preflight 人工项「模拟备份失败并收到运维告警」永不可达。
- 建议：按现状重写 DEPLOY §3.4/§三 与打包说明（标注「通道已移除，故障只在后台状态页可见」），或恢复一条最小 webhook 通道。

### P2（中）

**安全**
- S1 诊断/状态上报口无限流：`server/app/routes/diagnostics.py:18-22`、`routes/health.py:19-22` 整包 `get_json` 且全站 `MAX_CONTENT_LENGTH=64MB`，对比投稿口 `records.py:68` 有 `@upload_guard`；持共用 API_KEY 者可按线速发 64MB JSON 撑爆 8 线程内存。（新发现；AUDIT-10-24「限流扩展不修」原文只覆盖 records/登录）

**正确性与健壮性**
- C1 写锁横跨图片落盘+PIL 解码：`server/app/services/records_service.py:291→319` 空 UPDATE 取锁后事务内做 `save_image`（含全量解码+缩略图），超过 `busy_timeout=5000`（`db.py:49`）时并发写入方报 `database is locked` → 500。建议把 `save_image` 移到取锁前（失败路径已有 `delete_image` 兜底）。（新发现）
- C2 运维状态只看结果不看时效、备份无补跑：`server/app/status.py:230,252` 见 `status=="ok"` 即绿，`ops_task_states.last_success_at` 写入后全仓无读取方；`bot/scheduler.py:223-231` 夜间备份错过无启动 catchup（archive 有 `:257`）。调度停摆后镜像/维护长期绿灯。建议加时效判据（>48h 转 WARN）+ backup 补 catchup。（新发现）

**部署配置与文档一致性**
- D1 备份保留默认值自相矛盾：`docs/DEPLOY.md:82` 写「默认保留最近 10 份」，`server/app/config.py:80`、`.env.example:25`、DEPLOY:138 均为 30。（新发现，陈旧数字）
- D2 第五份编排文件游离口径外：`deploy/nas/docker-compose.nobuild.yml` 受 git 跟踪但 DEPLOY §六「四份」未提；`:15` 仍是 `user: "0:0"`（§六:850 称已收敛 UID1000），且无 healthcheck/日志限流/资源限制、硬编码 8080。建议删除或补进 §六 表并标注用途。（新发现）
- D3 preflight 占位符判据不含本仓库真实占位符：`scripts/preflight_check.py:38-61` 标记集为 changeme/example 等，而 `.env.example:4-7` 用「请替换为随机字符串/强密码」，现仅靠 `:112` 长度<12 兜底；占位符改长即假通过。（新发现）

**性能与代码健康**
- Q1 夜间镜像对每个同尺寸文件做双端 SHA-256：`server/backup/mirror.py:57-58` 每晚全量读盘哈希存量；建议 `(size,mtime)` 快路径。（新发现）
- Q2 诊断页无界加载：`server/app/services/generation_diagnostics.py:301` `recovery_summary` 全量 `.all()` 无 LIMIT。（新发现）
- Q3 归档图每次 HTTP 请求重算整文件 SHA-256：`server/app/services/archive_service.py:834` `find_archived_image → _sha256(path)`；建议只在校验 job 验哈希。（新发现）

**运维告警与可观测性**
- O1 日报/终版巡检失败只写日志不写状态：`bot/scheduler.py:106-118` 仅 `logger.exception`，对比 retention `:143`、archive `archive_service.py:664` 均 `mark`；与 README:208「每个定时任务写 ops_task_state」不符。（新发现）
- O2 调度器停摆探针仍绿：`server/app/services/health_service.py:107` `ready` 只含 db/data_dir，scheduler off/error 不影响 200；状态卡 `status.py:37-46` 也无调度器行。（新发现）
- O3 磁盘超阈值/磁盘检查失败只落日志：`bot/scheduler.py:81-87`，承诺的 `ops-alerts.jsonl` 不存在，容器日志 10m×3 轮转后即消失（状态页 `status.py:205-206` 已兜底超阈值本身，但「检查失败」无留痕）。（新发现）

**测试覆盖缺口**（README 声称的测试项全部属实无虚报）
- G1 归档校验/续跑写路径无测试：入口 `server/app/web/views.py:302`（POST `/storage-archive/verify`）→ `web/storage_archive.py:163`，`grep 'storage-archive/verify' tests/` 为空。
- G2 代理别名合并/拆分无 HTTP 层测试：入口 `server/app/web/partners.py:188`（POST `/partners/aliases`，含审计与 IntegrityError 回滚），仅服务层有测。
- G3 年度归档定时任务包装层零测试：`bot/scheduler.py:145 archive_job`（含 catchup 中断续跑），`grep 'archive_job' tests/` 0 命中。

**数据链路口径**
- X1 死参数 `failure_group` 静默忽略：`server/app/services/records_service.py:74` + `routes/records.py:58` 读取但 `build_filtered_query` 无该分支，旧链接假筛选返回全部 success；建议删除或非空返 400。（新发现）
- X2 生成异常页「投稿」链接对软删记录失效：`web/templates/generation_issues.html:87` 跳 `web.records?record_id=`，而 `web/record_pages.py:22` 与列表基线强制 `is_deleted=False` → 空列表；API 侧 `routes/records.py:336` 却可读已删记录，UI/API 可追溯口径不一致。（新发现）

### P3（低，择机处理）

- 安全：`hmac.compare_digest` 遇非 ASCII 抛 TypeError → 500 而非 401（`auth.py:34,152`，已实测）；`FLASK_DEBUG=1` 即 Werkzeug 调试器 + 0.0.0.0 而 preflight 无该项判据（`run.py:56-57`、`Dockerfile:38`）；DEPLOY §5.5 称「没有后台账号管理页」但 `/accounts` 已存在（`web/accounts.py:65`）。
- 正确性：`generation_diagnostics.py:207-212` occurrences 读改写非原子；`web/accounts.py:136-176` 最后管理员 check-then-commit 竞态可双降级；`backup/store.py:141-149` 最终 `.db.gz` 非原子写、半截文件会被当「最新备份」；`archive_service.py:691-696` `verify_year` 不取 archive.lock。
- 部署：HEALTHCHECK 参数漂移未入 §六 表（Dockerfile start-period 15s vs compose 40s、lean timeout 5s）；`docker-compose.yml:78` 断链引用「DEPLOY §3.4 autoheal」（§3.4 实为运维告警）；preflight 人工项仅 7 条 vs DEPLOY 约 16 条却写「照抄」；`package_nas.py:3-10` docstring 漏列实际产物；`GRAY-RELEASE-DAY.md:29` 引用已不存在的 `REPORT_SENDER`；若干运行时环境变量（`PSLUYONG_PID_FILE/RUN_MODE/SOURCE_FINGERPRINT/GIT_SHA` 等）未在 `.env.example` 说明。
- 性能：`runtime.py:99-109` `_SOURCE_CACHE` 无锁（对比 `status.py:22` 已加锁）；`mirror.py:83-95` `dir_size_bytes` 重复 rglob 未复用 `dir_usage` 缓存；`partners.py:24-28` enrich 半年按日计数全量入 dict；`records_service.py:169-188` facet 每页 DISTINCT 全扫无缓存。
- 告警：preflight 人工项「模拟备份失败并收到运维告警」因 N1 无法完成（与 P1 同源）。
- 测试：`/api/v1/generation-events/issues` 只读接口无测；归档详情/快照页无测；`period_job`/`job`（daily_report）cron 包装薄层无测（服务层均有测）。
- 数据：`generation_issues.html:25` outcome 筛选下「异常次数」仍按 issue_key 全量累计（8d54c7f 残留，事件表已严格按 outcome）；`status.py:113` 系统状态「N 条」未滤 `status=success`（仅历史库残留 failed 行会虚高）。

### 已核对无问题的领域（摘自七维度「无发现」清单）

- CSRF：24 个写路由全覆盖（20 个会话写入口全有 `@csrf_protect`/`validate_csrf_token`，4 个 API_KEY 豁免成立；reviewer 复核计数）。
- 上传与路径：扩展名白名单 + Pillow 真解 + 内容一致；路径穿越 resolve 后校验；归档 kind 白名单。
- 密钥处理：日志无明文密钥；rotate_secrets 掩码 + 备份拒绝入库；package_nas 默认不打 `.env`。
- 反代：ProxyFix/hops/限流取值与 DEPLOY §5 一致；仓库统一 `request.remote_addr`。
- 响应头：nosniff/XFO/Referrer-Policy/Permissions-Policy/HSTS 齐备。
- 判重与并发：写锁内先查 + 部分唯一索引 + IntegrityError 双兜底；WAL/busy_timeout/PRAGMA 正确；共享缓存 status/dir_usage/ratelimit 均已加锁。
- 备份热备/恢复互斥：restore 全程持 service.lock；报表 save_version 幂等 + 文件锁。
- 统计口径：总览/报表/期刊/代理/记录/核对六处 `is_deleted=False AND status='success' AND work_date BETWEEN` 同一 WHERE（reviewer 复核六处行号属实）；时区统一 `BUSINESS_TIMEZONE`；归档快照与实时并排展示为已设计。
- 8d54c7f 生成异常整页筛选修复**主修复完整**（三处同传 outcome/code、tests 覆盖），仅剩 X 组 P3 残留。
- 部署：§六漂移表 9 行仍与现状相符；两 Dockerfile COPY 与 .dockerignore 精确对应；`.env.example`↔代码键双向覆盖；preflight 四态/退出码/`--strict` 与 DEPLOY §四完全一致；端口/时区/tag 规则四处一致。
- 死代码抽查（bot/panels/search/auth_admin/archive CLI）均有真实入口；依赖全锁现代大版本。

### 已知限制（历史已决策，不重报）

CSP 未下发（待内联脚本外置）；限流内存态单进程适用；client_setup 明文展示 Key 供分发；单 Key 信任模型；instance.lock 只检测不拦；patrol 只补昨天；audit 导出无上限；unhealthy 不触发 restart（compose 已承认，建议外部盯 `/health/ready`）；归档快照不回写软删。

### 需现场核对（本机无 NAS 凭据，无法验证）

- `docker exec psluyong-lite python -m server.backup --list`（备份存在与份数）
- `--rehearse-latest` 恢复演练、`IMAGES_MIRROR_DIR` 是否指向异盘（preflight `--strict --base-url http://NAS:8080`）
- `PRAGMA journal_mode`、单容器运行、启动日志无多实例警告、`ENABLE_SCHEDULER=1` 且当天日报可见。

## [S1] Problem

用户要求全面检查目前部署在 NAS 服务器上的代码，讲清楚还需要完善和优化什么。
NAS 上运行的是 Docker 镜像（`server/` + `bot/` + `core/` + 两个运维脚本）及其
部署配置（两份 Dockerfile/compose、`.env.example`、preflight 脚本）。仓库虽有
历史审计文档（`docs/AUDIT-2026-10-23/24.md`、`docs/项目稳定性检查-2026-12-23.md`），
但没有一份针对"当前 HEAD（8d54c7f）镜像内一切 + 部署配置"的最新分级结论。

## [S2] Design

### S2.1 范围

**在范围内（即"镜像内一切 + 部署配置"）：**

- `server/`（Flask 应用、路由、服务、模板、备份、归档）、`bot/`（调度器）、
  `core/`（服务端引用的纯 Python 部分）；
- 镜像内运维脚本 `scripts/rotate_secrets.py`、`scripts/preflight_check.py`；
- `requirements.txt` 依赖健康度；
- 根 `Dockerfile`、根 `docker-compose.yml`、`deploy/nas/Dockerfile.lean`、
  `deploy/nas/docker-compose.yml`、`.env.example`、`.dockerignore`；
- 与 `docs/DEPLOY.md`（及其他被部署流程引用的文档）的一致性；
- `scripts/package_nas.py` 打包产物与部署文档的匹配性。

**不在范围内：**

- `client/`（Tauri/Vue/sidecar）——装在员工 Windows 机，不在 NAS 上；
- 连真实 NAS 的在线检查（本机无 NAS 凭据）——改为输出可现场执行的核对命令；
- **本轮不改代码**：只出分级结论与建议，修复另起迭代（除非用户随后明确要求修）。

### S2.2 审计维度与方法

七个维度并行取证，最后汇总统一去重：

1. **安全**：鉴权/会话/CSRF、上传与路径处理、限流、密钥处理、响应头、
   反代场景（TRUST_PROXY/FORCE_HTTPS）、单 Key 信任模型的实现是否与文档一致。
2. **正确性与健壮性**：路由与服务层逻辑、并发与 SQLite/WAL、调度器与定时任务、
   备份/镜像/归档/保留期清理的失败路径、错误处理与降级。
3. **部署配置与文档一致性**：四份部署配置（DEPLOY.md §六的漂移表）是否仍与
   现状一致、`.env.example` 键与代码读取键的双向覆盖、preflight 判据与文档口径、
   打包脚本产物。
4. **性能与代码健康**：热路径与缓存、死代码/无调用方模块、依赖漏洞、
   测试覆盖缺口（仅指出，不追求补测试）。
5. **运维告警与可观测性**：定时任务、备份/镜像/归档失败路径、告警通道
   （webhook / `ops-alerts.jsonl` / `ALERT_*` 配置）、监控探针
   （`/health/ready`、`ops_task_state`）是否真能把故障送到人面前；
   有告警代码却没配置面/没文档的路径要点名。
6. **测试覆盖缺口**：从入口（路由、定时任务、CLI、打包/轮换脚本）反查测试，
   指出哪些高风险路径没有回归测试护着；只指出，不补测试。
7. **数据链路口径一致性**：客户端上报 → 入库 → 统计口径 → 报表归档
   （records/generation_events/report_revisions）的一致性与可追溯性，
   重点核对"同一指标在不同页面是否同口径"。

**证据标准**：每条发现必须带 `文件:行号` 或命令输出；先对照历史审计文档与
`docs/decisions/OPEN-DECISIONS.md` 标注"已知限制（评估过不改）/已修复/新发现"，
禁止把已决策的限制当新问题重报。无法验证的（如真实 NAS 现场状态）明确标
"需现场核对"并给出命令。

### S2.3 结论分级

- **P0 阻断**：数据丢失、安全失守、服务不可达；
- **P1 高**：真实缺陷或高风险，应在下轮修复；
- **P2 中**：值得优化但可排期；
- **P3 低**：整洁性/文档措辞/锦上添花。

### S2.4 交付物

- 对话中给出分级结论摘要（用户要求"讲下"）；
- 完整发现与证据写入本文档 `Report`（不另建报告文件）；
- 经独立 reviewer 审查后 `status: delivered`。

## [S3] Out of Scope

- 客户端（`client/`、sidecar、Rust 外壳）的审计；
- 本轮任何代码修复、依赖升级、配置改动（工作区内除本文档外零改动）；
- 连接真实 NAS 的在线探测与现场配置核查；
- 历史审计文档中已判定"已知限制/已决策不改"事项的翻案（只引用，不重开）。

## Tasks

- [x] T1: 基线验证 — acceptance: `pytest tests -q`、`ruff check`、`scripts/preflight_check.py` 三条命令在工作区实跑，结果按 PASS/FAIL/PRE-EXISTING 记录 (covers: S2.2)
- [x] T2: 安全维度审计 — acceptance: 鉴权/CSRF/上传/路径/限流/密钥/反代七个子域逐项给出"无发现"或带 file:line 的分级发现 (covers: S2.2)
- [x] T3: 正确性与健壮性审计 — acceptance: 路由/服务/调度器/备份归档/并发五个子域逐项给出"无发现"或带 file:line 的分级发现 (covers: S2.2)
- [x] T4: 部署配置与文档一致性审计 — acceptance: 四份部署配置、.env.example 键覆盖、preflight 口径、打包脚本逐项给出一致性结论与漂移清单 (covers: S2.2)
- [x] T5: 性能与代码健康审计 — acceptance: 热路径/死代码/依赖健康给出带证据的发现 (covers: S2.2)
- [x] T6: 运维告警与可观测性审计 — acceptance: 告警通道、探针、运维任务状态三条链路逐项给出"故障能否送达"结论与带 file:line 的缺口 (covers: S2.2)
- [x] T7: 测试覆盖缺口审计 — acceptance: 从路由/定时任务/CLI 入口反查，给出"无回归测试护住的高风险路径"清单 (covers: S2.2)
- [x] T8: 数据链路口径一致性审计 — acceptance: 上报→入库→统计→报表四段逐项核对，给出口径不一致或不可追溯的带证据发现 (covers: S2.2)
- [x] T9: 汇总去重、独立审查并定稿 — acceptance: reviewer 对全部发现复核通过（或 critical 已修正），Report 填毕、status: delivered (depends: T1, T2, T3, T4, T5, T6, T7, T8)

## Journey log

- **2026-12-27 · PowerShell 往返读写会毁掉 UTF-8 文档**：用
  `Get-Content -Raw` + `Set-Content`（PowerShell 5.1 默认 ANSI/GBK）给规格文档
  勾选任务复选框，导致约 235 处多字节 UTF-8 序列损坏，被独立 reviewer 抓出。
  教训：编辑含中文的文件一律用支持 UTF-8 的编辑工具，或显式
  `-Encoding UTF8`；改完做一次严格 UTF-8 校验
  （`UTF8Encoding($false,$true).GetString(bytes)`）。
- **2026-12-27 · 告警链路是"文档-代码"漂移的典型**：807851b 删除了
  `bot/ops_webhook.py`、`bot/report_alert.py` 但 DEPLOY.md 与打包说明未同步，
  两个独立维度（部署一致性、告警可观测）各自撞出同一条 P1——按入口反查
  （文档声称 vs 代码实现）比按文件遍历更容易抓到这类问题。
