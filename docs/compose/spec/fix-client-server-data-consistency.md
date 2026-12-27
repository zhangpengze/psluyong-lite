---
feature: fix-client-server-data-consistency
status: delivered
updated: 2026-12-27
source: main
---

# 客户端—服务端数据一致性与对比口径修复

## Report

**What was built** — 修复全链路核验发现的 7 项缺陷（P8 测试数据污染按 Out of Scope 排除）。
(1) P7：`report_metrics.previous("day")` 由 `start-7*DAY` 改为 `start-DAY`，删除
`time_range.comparison` 的 `kind="day"` 特例分支，使日报、期刊分析 `today/yesterday`
预设、数据总览、合作代理对同一日期给出**同一对照期**；`reports.html` 标签改「前一天」、
`主管报表使用说明.md` 同步。(2) P3：`GenerationEvent` 增 `journal_name` 列（通用补列器
自动迁移）、`parse_event` 白名单接收、`to_dict` 回传，生成异常页「期刊 / 代理」列改为
`journal_name or template_name`（旧事件回退不显空）；`job_key` 非 64 位十六进制置空前
补 `logger.warning`。(3) P4：`MAX_AUTHOR/MAX_TITLE` 由 200/200 收紧为 50/100，与员工手册、
前端、sidecar 对齐。(4) P5：`_clean` 与 `warnings` 解析在实际截断时记 warning
（含 field/got/limit 与 items/kept/clipped）。(5) P6：`_mask` docstring 改为如实描述
明文预览行为，不再宣称「截屏看不到全密钥」。(6) P1/P2：`client_sync` 由 6 行清理到 1 行
（删除 2 行乱码 + 4 行不可复现 device，去重后 5 行），全库无乱码；客户端
`%APPDATA%\psluyong-lite\config.json` 的 `last_template_id` 修正为 `中国收藏.psd`、
`config.json.bak` 的 `employee_name` 修正为 `张三`（改动前已备份）。
新增 4 条回归用例；`test_calendar_edges` 与 `test_open_day_defers_volume_alert_until_closed`
的夹具随新口径更新。

**Verification** — `.venv/Scripts/python.exe -m pytest tests -q`：**1132 passed, 1 skipped**
（`test_ps_connector` 的 GBK 线程告警为 PRE-EXISTING，与本轮无关）；
`cd client && npm run typecheck`：exit 0；`cd client && npm test`：34 files / 246 tests passed。
启动日志出现 `数据库升级：补齐列 generation_events.journal_name`（P3 自动迁移）。
Playwright(Edge) 实测四页对照期一致：日报 `day=2026-12-26` → 对照期 2026-12-25 且标签
「前一天」；期刊分析 `range=yesterday` → 2026-12-25（修复前 2026-12-19）；期刊分析
`range=today` → 2026-12-26（修复前 2026-12-20）；数据总览 `range=yesterday` → 「较前天」。
生成异常页期刊列显示 `今日农业 · 测试代理A`；数据健康页「在用 1 组」且仅剩
`测试员工01 · DESKTOP-VSN99C7 081284`。独立 reviewer 对 spec 合规、正确性、代码一致性
三项分别给出通过结论，**无 critical**。

## [S1] Problem

对「员工客户端 → 主管后台 → 页面展示」做全链路核验后，确认 7 项缺陷（P8 为测试数据污染，不修）：

1. **P7 对比口径自相矛盾**：同一天用不同控件选中会得到不同对照期。实测 2026-12-26：
   - 期刊分析「昨天」预设 → 对照期 2026-12-19（7 天前）
   - 期刊分析自定义填 12-26~12-26 → 对照期 2026-12-25（昨天）
   - 数据总览 `range=yesterday` → 2026-12-25；合作代理 start/end → 2026-12-25
   - 日报 `day=` → 2026-12-19

   根因：`time_range.comparison()` 把 preset `today/yesterday` 映射为 `kind="day"`，
   走 `report_metrics.previous("day")` 的 `start - 7*DAY` 特例分支；`custom` 则走等长前一段。
   除该分支外，全站已落在「前一天」。

2. **P3 字段静默丢弃 + 列头与内容不符**：客户端 `reporter.py:120` 发送 `journal_name`，
   服务端 `parse_event()` 白名单无此项、`GenerationEvent` 无此列，字段被静默丢弃；
   而生成异常页列头写「期刊 / 代理」（`generation_issues.html:71`），实际渲染
   `event.template_name`（PSD 文件名/期刊时间）——两者在测试数据里恰好同为「今日农业」才未暴露。

3. **P4 上限口径不一致**：服务端 `MAX_AUTHOR/MAX_TITLE = 200`（等于 DB 列宽），
   而员工手册 `docs/员工手册.md:25`、前端 `useRecordValidation.ts`、sidecar
   `routes_export.py:124` 均为 50/100；同组 `partner` 两边都是 100。服务端是信任边界，
   却比产品规则宽松。

4. **P5 静默截断**：`records.py` 的 `_clean()` 与 `warnings` 解析在超限时直接截断
   （`error_message` 500、`client_machine` 100、`ps_version` 64、`warnings` 500×50），
   无任何日志，存储值与客户端提交值不一致且不可追溯。

5. **P6 安全文案自相矛盾**：`client_setup.py` 的 `_mask` docstring 宣称
   「完整值只在页面数据属性里…截屏/旁人路过看不到全密钥」，而 `client_setup.html:20-22`
   的「发给员工」`<pre>` 明文渲染完整密钥。

6. **P1 数据乱码**：`client_sync.employee` 有 2 行 `寮犱涁`（全库仅此 2 处乱码）。
   已验证 `"张三".encode("utf-8").decode("gbk") == "寮犱涁"`，污染发生在客户端本地配置层
   （外部 PowerShell 5.1 脚本按 cp936 读 UTF-8 再写回），服务端全仓无 gbk/cp936 解码。
   `%APPDATA%\psluyong-lite\config.json` 的 `last_template_id` 同样是乱码
   `涓浗鏀惰棌.psd`（应为 `中国收藏.psd`）。

7. **P2 不可复现的设备行**：`client_sync` 6 行中仅 2 行的 `device` 能被当前
   `uuid5(sync_id, employee_name)` 复现，其余 4 行来自不同 `PSLUYONG_DATA_DIR`
   测试目录，永久无法再上报，却仍计入「在用 6 组」。服务器只收到不透明 hash，
   **无法在代码侧识别不可复现行**，只能靠数据清理。

## [S2] Design

### S2.1 Workspace override

按用户明确指示，在 `main` 上原地改动，不建 linked worktree（与前序
`cleanup-qq-residue-and-polish-workflow` 的 workspace override 一致）。
compose 文档路径 `docs/compose/spec/fix-client-server-data-consistency.md` 即源文档。

### S2.2 P7 —「日」基线统一为前一天

**契约**：单日周期的对照期一律为 `本期起始日 - 1 天`，与控件选择方式无关。

- `server/app/services/report_metrics.py` `previous(kind, start, end)`：
  `kind == "day"` 分支由 `start - 7 * DAY, start - 7 * DAY`
  改为 `start - DAY, start - DAY`；同步改写该分支上方的设计注释
  （原注释解释「沿用相同星期几避免周末误判」，须改为说明已统一为紧邻前一日）。
  `week`/`month`/`custom` 分支不动。
- 影响面（均已核对，全部落到「前一天」，无需另行改动）：
  - 日报 `snapshot()` → `previous(kind)`
  - 期刊分析 `time_range.comparison()` 在 preset=`today`/`yesterday` 时的 `kind="day"` 分支
  - 数据总览 `_baseline()` / `acceptance_overview` 本就是 `start - 1`，不变
  - 合作代理 `partners.py:44` 强制 `preset="custom"`，走等长前一段，不变
- 标签与文档同步：
  - `server/app/web/templates/reports.html:49`：`'上周同日' if day else '上期'`
    改为 `'前一天' if day else '上期'`（相对本期日而非今天，日报回看历史日时仍准确）。
  - `docs/主管报表使用说明.md:60`：「日报对照上周同日」改为「日报对照前一天」。
- **不改** `acceptance_summary.html:5` 的 `近 7 天 / 前 7 天` 图例——它描述的是
  单日视图下 `stats.series` 的 7 天折线窗口，与 KPI 对照期是两回事。

### S2.3 P3 — `journal_name` 落库并修正期刊列

**契约**：诊断事件携带的 `journal_name` 必须落库并在生成异常页正确呈现。

- `server/app/models.py` `GenerationEvent` 增列
  `journal_name = Column(String(200), nullable=False, default="")`，
  紧邻 `template_name` 以保持字段分组。
  `run_migrations()` 是通用补列器（按模型补齐缺失列），**无需手写迁移**。
- `server/app/services/generation_diagnostics.py` `parse_event()` 返回字典增
  `"journal_name": _text(payload.get("journal_name"), 200)`，
  与 `template_name` 同级（`record_event()` 用 `GenerationEvent(**event)` 落库，自动接通）。
- `server/app/models.py` `GenerationEvent.to_dict()` 增 `"journal_name"`，
  使 `/api/v1/generation-events` 与模板同源。
- `server/app/web/templates/generation_issues.html:82`：
  「期刊 / 代理」列改为 `event.journal_name or event.template_name`，
  旧事件（列为空）回退 PSD 文件名，不显示为空；`partner_name` 拼接逻辑不变。
- `job_key` 静默置空改为留痕：`generation_diagnostics.py:95-96` 在置空前
  `logger.warning(...)` 记录 `event_id` 与原始长度，便于排查「重试后恢复」漏计。

### S2.4 P4 — 服务端作者/标题上限收紧到 50/100

**契约**：服务端为产品规则的唯一裁决点，与员工手册、前端、sidecar 一致。

- `server/app/routes/records.py`：`MAX_AUTHOR = 200 → 50`，`MAX_TITLE = 200 → 100`。
- 其余 `MAX_*`（partner/journal/template/employee）保持等于列宽，不动。
- `bounded()` 仅在 `create_record` 使用，无测试或 seed 数据依赖 200（已 grep 确认
  无 author>45 / title>95 的字面量），收紧无回归风险。
- 错误文案沿用共享 helper 的既有格式 `f"{label}不能超过 {limit} 字"`（即
  「作者不能超过 50 字」），与前端 `useRecordValidation` 的「作者最多 50 字」
  措辞不同但语义一致；本轮不改 helper 格式，以免波及其余字段的提示。

### S2.5 P5 — 静默截断留痕

**契约**：任何写库前的截断都必须留下可检索的日志，存储值与提交值的差异可追溯。

- `server/app/routes/records.py` `_clean(value, limit)`：当 `len(value) > limit` 时
  `logger.warning("投稿字段超长已截断 field=%s got=%s limit=%s", ...)`。
- `warnings` 解析处（`[:500]` / `[:50]`）同样在发生截断时记一条 warning。
- 不改变截断行为本身（有界存储是设计意图），只补可观测性。

### S2.6 P6 — 订正 `_mask` 文案

**契约**：安全描述必须与页面实际行为一致。

- `server/app/web/client_setup.py` `_mask` docstring 改为如实描述：
  「发给员工」预览区按产品设计明文展示完整密钥（便于复制发送，页面已提示勿发公开群），
  掩码只用于下方「连接密钥」展示与列表；不再宣称「截屏看不到全密钥」。
- 同步核对 `client_setup.html` 的提示文案，若与实现冲突一并订正；**不改**明文预览行为
  （那是「发给员工」的功能本身）。

### S2.7 P1/P2 — 存量数据清理

**契约**：清理后 `client_sync` 只保留当前代码可复现的行，且用户本地配置无乱码。

- **服务端 dev DB**（`server/data/app.db`，需先停掉本会话启动的服务以释放写入）：
  删除 `client_sync` 中 5 行——2 行乱码 `寮犱涁`（`f4a75a4f…`、`fe80c5c8…`）
  与 4 行不可复现行（`f4a75a4f…`、`e9852e05…`、`536015e5…`、`7830dec9…`，去重后共 5 行）；
  保留 `0812840a…`（`测试员工01`，可被当前 `uuid5(sync_id, employee_name)` 复现）。
  该表语义是「上报时点快照」（见 `docs/数据链路核对-2026-12-24.md`），
  客户端 60s 心跳会按正确身份重建。
- **客户端本地配置**（`%APPDATA%\psluyong-lite\`，仓库外用户文件）：
  - `config.json`：`last_template_id` 由 `涓浗鏀惰棌.psd` 修正为 `中国收藏.psd`
    （磁盘模板目录实存该文件）。
  - `config.json.bak`：`employee_name` 由 `寮犱涁` 修正为 `张三`。
  - `config.broken-20261121-030418.json` **不改**——它是刻意保留的损坏现场证据。
  - 改动前先复制到带时间戳的 `.bak`，保证可回滚；若 sidecar 正在运行则先确认其状态，
    避免写入与进程自写冲突。
- 清理脚本只做定向 UPDATE/DELETE，不重建表、不动 `records`（已确认全库无乱码）。

### S2.8 Verification

- 后端：`.venv/Scripts/python.exe -m pytest tests -q`（含更新后的
  `test_report_center.py::test_calendar_edges`、新增的 journal_name 与上限用例）。
- 前端：`cd client && npm run typecheck` 与 `npm test`（本轮不改前端逻辑，
  仅确认无连带破坏）。
- 口径复核：以真实服务 + Playwright 复测——日报、期刊分析（`range=today` 与
  `range=custom` 单日两条路径）、数据总览、合作代理对同一日期给出**相同**对照期。
- 数据复核：`client_sync` 剩余行的 `device` 均可被当前代码复现；全库无 `寮犱涁`；
  `config.json.last_template_id` 可解析为磁盘实存文件。
- 展示复核：生成异常页「期刊 / 代理」列在旧事件上回退 `template_name` 不显空。

## [S3] Out of Scope

- 不改 P8 项（`E2E-TEST` 与 `DESKTOP-VSN99C7` 不匹配、备份「3 天前」的取整口径）
  —— 均为测试数据或可接受的展示约定。
- 不改客户端 50/100 产品规则本身，也不放宽前端校验。
- 不改「发给员工」明文预览的交互行为，只订正文案。
- 不为 `journal_name` 新增生成异常页的筛选/统计维度（本轮只保证落库与列展示）。
- 不改 `sync-id` 派生算法、不新增设备身份治理机制。
- 不做全仓重构、依赖升级、CI/部署改动。
- 不创建 PR/MR、不推送、不合并；Finish 阶段需用户确认。

## Tasks

- [x] T1: P7 统一「日」基线为前一天 — acceptance: `previous("day", d, d) == (d-1, d-1)`；日报、期刊分析 `range=today` 与 `range=custom` 单日、数据总览、合作代理对同一日期显示同一对照期；`reports.html` 与 `主管报表使用说明.md` 标签同步；`test_calendar_edges` 更新后通过 (covers: S2.2)
- [x] T2: P3 落库 `journal_name` 并修正期刊列 — acceptance: 新事件经 `/api/v1/generation-events` 可见 `journal_name`；生成异常页列显示所属期刊、旧事件回退 `template_name` 不显空；`job_key` 置空前有 warning 日志 (covers: S2.3)
- [x] T3: P4 服务端上限收紧到 50/100 — acceptance: 超长 author/title 提交返回 400，文案为服务端 `bounded()` 统一格式「作者不能超过 50 字」「标题不能超过 100 字」（与前端「最多」措辞不同，属既有共享 helper 格式，本轮不改）；全量 pytest 通过 (covers: S2.4)
- [x] T4: P5 截断留痕 — acceptance: 构造超长 `error_message`/`client_machine`/`warnings` 提交，日志出现字段名与 got/limit，存储值仍被截断 (covers: S2.5)
- [x] T5: P6 订正 `_mask` 文案 — acceptance: `_mask` docstring 与 `client_setup.html` 提示不再宣称「截屏看不到全密钥」；明文预览行为不变 (covers: S2.6)
- [x] T6: P1/P2 存量数据清理 — acceptance: `client_sync` 剩余行 device 均可被当前 `uuid5(sync_id, employee)` 复现；全库无 `寮犱涁`；`config.json.last_template_id` 解析为磁盘实存文件；改动前有可回滚备份 (covers: S2.7)
- [x] T7: 全量验证与独立 review — acceptance: pytest + typecheck + vitest 全绿；Playwright 复测四页对照期一致；reviewer 对 spec 合规、正确性、代码一致性给出结论 (depends: T1, T2, T3, T4, T5, T6) (covers: S2.8)
- [ ] T8: Finalize 文档并询问 Finish 方式 — acceptance: 本文档 status=delivered、Report 填写、任务勾选；用户确认后再决定提交/推送/PR (depends: T7)

## Journey log

- 2026-12-27：Step 0 确认在 main、工作区干净、无 AGENTS.md；前序 compose spec 采用过 main 原地改的 workspace override，本次沿用并记录。
- 2026-12-27：Grill 阶段实测推翻了初版报告对 P7 的部分描述——初版称「日报/总览趋势用 7 天前」，实际只有日报与期刊分析的 `today/yesterday` 预设走 7 天分支，数据总览/合作代理/期刊分析自定义均已是前一天；根因收窄为 `time_range.comparison` 的 `kind="day"` 特例。
- 2026-12-27：Grill 阶段发现 P3 附带一个未在初版报告中列出的展示缺陷：生成异常页列头「期刊 / 代理」渲染的是 `template_name` 而非所属期刊，因测试数据两者同名而未暴露。
- 2026-12-27：P4 初版表述为「客户端过严导致入口丢数据」，核对员工手册与前端校验后修正为「服务端过宽、未在信任边界强制产品规则」，修复方向随之反转为收紧服务端。
- 2026-12-27：reviewer 指出 spec T3 引用的错误文案「作者最多 50 字」是前端措辞，服务端 `bounded()` 实际输出「作者不能超过 50 字」——已改 spec 文案与 S2.4 说明，保留 helper 既有格式不改代码。
- 2026-12-27：**异常事件**——工作树在 review 期间被第三方提交为 `0eea985`（reflog：16:57:08 `reset` → 17:00:25 `commit`）。本轮主控与 reviewer 均未执行任何变更型 git 命令，仓库无 git hooks，`.ruff_cache` 最后写于 12-23（排除 ruff 刚跑）。该提交除本轮 12 个文件外还带入 spec 未声明的 `bot/scheduler.py`（3 处 `except Exception as e` → `except Exception`，移除未使用绑定，`logger.exception` 不引用 `e`，功能等价）。**未推送**（本地 `main` 领先 `origin/main` 14 个提交，其中 13 个为本轮之前既有）。已向用户披露并等待处置决定，未擅自 amend/reset。
