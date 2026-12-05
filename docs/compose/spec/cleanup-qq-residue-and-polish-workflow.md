---
feature: cleanup-qq-residue-and-polish-workflow
status: delivered
updated: 2026-12-05
source: main (user chose in-place, uncommitted worktree)
---

# 清理 QQ 残留并完善现有工作流程

## Report

**What was built** — 在 main 现有 WIP 基线之上完成两项工作：(1) 彻底清除 QQ/NapCat/OneBot 残留——产品文案、Rust/TS/Vue/JS 注释、`.env` 明文密钥、README/决策/计划/部署/CI 文档、QQ `.pyc` 缓存全部清理，可插拔 `Sender` 抽象保留；三份定点审计文档加「历史快照」横幅以保留证据完整性。(2) 打磨 WIP 工作流程——设置保存快照回填、API Key 必填与内联错误、底栏异常详情收纳、TIFF 预览链路、历史失败展开与错误复制、记录灯箱打开输出目录等均核对通过；抽出 `shouldCloseStatusDetail` 纯函数并补 2 例单测，使底栏复位行为可测。Playwright 渲染主窗/设置/记录三页确认无视觉回归。

**Verification** — `.venv/Scripts/python.exe -m pytest tests -q`：887 passed（修复 reviewer 发现后重跑 887 passed）；`cd client && npm run typecheck`：vue-tsc --noEmit 通过；`cd client && npm test`：19 files / 92 tests passed（新增 statusDetail 2 例）；`git grep -n -i -E 'qq|napcat|onebot|go-cqhttp'` 覆盖全部 tracked 文件（排除冻结审计文档/spec/lockfile 哈希/二进制）→ CLEAN；`.env` 无 NAPCAT_*。独立 reviewer 首次发现 5 处 active 文件遗漏（Rust 注释、部署步骤、docker-compose 注释、CI 注释、.env.example）均修复后复审 success，无 critical 遗留。

## [S1] Problem
仓库在 `main` 上有一批未提交 WIP（34 个文件，约 +930/-146），包含状态底栏收纳、设置保存快照防覆盖、TIFF/预览、API Key 校验等 UX/可靠性改进；这批改动尚未经过统一的打磨与回归验证。

同时，历史 QQ/NapCat 推送链路已被前序提交删除，但仍有残留：

- 后台日报页的「重推」确认文案仍写着「推送到配置的 QQ 群」；
- 客户端三处注释用「跟 QQ 隐藏一样」做类比，虽不影响功能，却保留品牌痕迹；
- `docs/decisions/ADR-001-bot-transport.md`、`docs/decisions/OPEN-DECISIONS.md` 及多份审计/计划文档仍描述 QQ/NapCat/官方机器人方案；
- README 第 196 行保留 NapCat 删除的决策表格行；
- 工作区 `.env` 仍含 `NAPCAT_WEBHOOK` / `NAPCAT_TOKEN` 明文密钥（`.env.example` 已声明不内置通道）；
- `bot/__pycache__` 与 `tests/__pycache__` 中残留 `qqbot_sender/qqbot_errors/qqbot_spike` 的 `.pyc` 缓存。

用户要求：在保留 WIP 的前提下原地完善，彻底清除 QQ 痕迹，并从功能正确性、UI/交互细节、性能与可靠性、测试回归四个方向打磨现有工作流程。

## [S2] Design

### S2.1 Workspace override
本次按用户明确指示，在 `main` 上原地使用当前工作区（含未提交 WIP），不建 linked worktree；前序 WIP 作为本次完善的基线，不回退、不另起提交。compose 文档路径 `docs/compose/spec/cleanup-qq-residue-and-polish-workflow.md` 即源文档。

### S2.2 QQ residue — thorough removal
- 产品文案：日报页「重推」确认信息改为与当前「可插拔 Sender / 未配置只存档」一致的措辞，不再提 QQ 群。
- 代码注释：客户端三处「跟 QQ 一样」改为描述机制本身（按距离决定贴边），不引用品牌。
- 本地配置：从工作区 `.env` 删除 `NAPCAT_*` 行；`.env.example` 已正确，不引入任何推送通道实现；不把 `.env` 纳入 git。
- 历史文档：删除 ADR-001；在 OPEN-DECISIONS 中移除 QQ 迁移三行（或改为不带 QQ 品牌的中性已关闭记录）；审计/就绪/灰度/计划文档只做必要的事实性清理，不重写历史结论；README 表格删去 NapCat 行。
- 构建缓存：删除 `bot/__pycache__` 与 `tests/__pycache__` 中 QQ 相关的 `.pyc`，不做全仓 pycache 删除。
- 保留项：可插拔 `Sender` / `REPORT_SENDER` / 运维 webhook 抽象与不内置通道的现状——这些不是 QQ 代码。

### S2.3 WIP polish — 功能正确性
- 设置保存并发：核对 `saveSnapshot` 回填逻辑，确保服务端规范化字段不会覆盖保存期间的新编辑，且校验失败能定位到具体字段与分组；补/修前端单测。
- TIFF 预览链路：核对 `client/sidecar/api_client.py` 的 `preview=1`、服务端 `records` 路由的预览分支与 `storage.image_preview_bytes`；JPEG/PNG 走原字节，TIFF 转 JPEG（EXIF 方向、透明通道合成白底）；补/修后端测试。
- 状态底栏收纳：核对「详情」展开状态在无异常时复位（App.vue watcher）、按钮语义（button 替代 a role=button）、受阻/待补报/死信说明可读；补组件测试。
- 历史表头吸顶/空状态、灯箱、记录表单等 WIP 改动做代码级核对，修复明显回归。

### S2.4 WIP polish — UI/交互细节
- 设置页五个分组滚动位置：切 tab 后从顶部开始；保存栏只在 dirty 时出现；首错字段内联红框与提示。
- 底栏异常摘要与详情分层：默认只显示简短计数，点「详情」展开完整原因与处理入口；无障碍语义（aria-expanded、可聚焦按钮）。
- 使用 better-ui / better-layout 的通用准则检查：间距、对齐、hover/focus、空状态、明暗主题，做局部微调；不引入视觉大改。

### S2.5 WIP polish — 性能与可靠性
- 预览转换只在 TIFF 等非浏览器原生格式进行，JPEG/PNG 零转换；转换失败返回 404/422 而不是把坏字节当预览。
- 状态底栏 watcher 复位，避免旧详情残留；切 tab 重置滚动，避免跨组错位。
- 不新增轮询/缓存机制；保持现有测试连接、补传并发互斥、超时结算等既有可靠性约束。

### S2.6 Verification
- 后端：`pytest tests -q`（含新增/修改的 storage、records 预览测试）。
- 前端：`npm run typecheck` 与 `npm test`（vitest）。
- 清理校验：全仓文本 grep 不应命中产品代码/文档中的 QQ/NapCat/OneBot 品牌字符串（历史审计文档若保留需说明）；`.env` 不含 `NAPCAT_*`；无 QQ `.pyc` 残留。

### S2.7 Out of scope
- 不新增任何 QQ/官方机器人/企业微信/飞书推送实现。
- 不回退或重写前序 WIP 的功能意图。
- 不做全仓重构、依赖升级或 CI/部署流程改动。
- 不创建 PR/MR、不在 main 上合并或推送；Finish 阶段需用户确认。

## Tasks
- [x] T1: 清理 QQ 残留（UI 文案、注释、.env、文档、pycache）— acceptance: 全仓 grep 产品代码/有效文档无 QQ/NapCat/OneBot 品牌命中；`.env` 无 NAPCAT_*；无 QQ pyc；保留 Sender 抽象（covers: S2.2）
- [x] T2: 核对并修复 WIP 功能正确性问题（设置保存快照、TIFF 预览、底栏详情）— acceptance: 相关前端/后端单测覆盖且全绿；typecheck 通过（covers: S2.3）
- [x] T3: UI/交互细节打磨（设置滚动、底栏详情、按钮语义、微交互）— acceptance: 组件测试通过，手动核对明暗主题与空状态无明显回归（covers: S2.4）
- [x] T4: 性能与可靠性核对（预览转换范围、状态复位、无新轮询）— acceptance: TIFF 才转换、JPEG/PNG 原字节；无异常时详情自动收起（covers: S2.5）
- [x] T5: 全量验证与独立 review — acceptance: pytest + vitest + typecheck 全绿；reviewer 对 spec 合规与正确性给出通过结论（depends: T1, T2, T3, T4）
- [x] T6: Finalize 文档并询问 Finish 方式 — acceptance: 本文档 status=delivered、Report 填写、任务勾选；用户确认后再决定本地合并/PR/推送/保留分支（depends: T5）— **用户裁决：先不提交，保持 main 工作区未提交状态**

## Journey log
- 2026-10-25：Step 0 发现 main 上有大量未提交 WIP；用户明确选择原地保留而非 worktree，并记录为 workspace override。
- 2026-10-25：QQ 运行时代码前序已删（仅缓存与文档/文案残留），因此本次“彻底清除”以残留清理与安全卫生为主，不重写已删除链路。
- 2026-12-05：独立 reviewer 发现首次 grep 只覆盖 `.py/.vue/.ts/.js/.json/.md`，漏掉 Rust 注释、部署步骤、docker-compose、CI 配置与 `.env.example` 五处 active 文件残留；改用「全 tracked 文件 + 显式白名单排除冻结审计文档/spec/lockfile 哈希」的 grep 口径后修复并复审通过。教训：清理类任务的验证必须按全文件类型搜索，不能按常见扩展名枚举。
- 2026-12-05：Finish 用户裁决「先不提交，保持未提交状态」——所有改动（含原有 WIP 基线）留在 main 工作区，未执行 git commit/push/PR/merge。
