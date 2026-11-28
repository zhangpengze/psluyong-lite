# 部署手册

## 一、服务端（绿联 NAS · UGOS Pro Docker）

> 流程按绿联官方「Docker 应用 → 项目」Compose 部署方式编写
> （官方教程：support.ugnas.com），与 UGOS Pro 社区成功案例一致。
> 其他 NAS 思路相同，只是建项目的入口不同。

### 0. 先配镜像加速（否则首次拉镜像可能卡住）

【Docker】应用 → 【镜像】页 → 右上角【设置】→ 找到 DockerHub 项 →
「加速器配置」，添加国内源并保存，然后重启 Docker 应用（或重启 NAS）生效：

    https://docker.1ms.run
    https://docker.xuanyuan.me
    https://dockerproxy.com

配一个就够，多配几个会自动 fallback。配完随便拉个 nginx 验证速度。

### 1. 准备目录

「文件管理」→ 共享文件夹 → 在 `docker` 下新建 `psluyong-lite`
（完整路径 `/volume1/docker/psluyong-lite`）。手工部署必须上传这些内容：

    Dockerfile  docker-compose.yml  requirements.txt
    .env.example  scripts/
    server/  bot/  core/

- `.env.example` 是配置模板，第 1 节末尾直接 `cp` 成 `.env`；漏了它只能照文档手写。
- `scripts/` 至少要有 `rotate_secrets.py`（密钥轮换）和 `preflight_check.py`
  （上线自检）；整目录上传即可，不要只挑一个文件。
- `docker-compose.yml` 用**仓库根目录那一份**（数据卷是 `./server/data`），
  不要和 `deploy/nas/` 下给打包 zip 用的那份混用——两者的目录结构不同。
- 只要源码，**不要**把开发机上的 `server/data` 拷进去（见第 4 节），
  也不要上传 `.venv/`、`node_modules/`、`client/`（客户端在员工机上装）。

然后准备 `.env`：

```bash
cd /volume1/docker/psluyong-lite
cp .env.example .env
```

编辑 `.env`，**必须**填这三项：

```bash
python -c "import secrets;print(secrets.token_urlsafe(48))"   # SECRET_KEY
python -c "import secrets;print(secrets.token_urlsafe(32))"   # API_KEY
# ADMIN_PASSWORD 自己起一个强密码
```

> 绿联文件管理默认隐藏以 `.` 开头的文件，`cp` 之后看不到 `.env` 是正常的：
> 文件管理 → 设置 → 常规设置 → 取消勾选「隐藏以 . 开头的文件」。

### 2. 启动（项目 Compose）

**推荐用流水线镜像**（§八）：`.env` 里写好 `PSLUYONG_IMAGE` / `PSLUYONG_IMAGE_TAG` 后，
只拉取不构建：

```bash
cd /volume1/docker/psluyong-lite
docker compose pull
docker compose up -d
docker compose logs -f server
```

【Docker】应用 → 【项目】→ 【创建】→ 项目目录选
`/volume1/docker/psluyong-lite` → 粘贴 `docker-compose.yml` 的内容
（或从本机导入该文件）→「立即部署」。图形界面同样会读 `.env` 里的镜像变量；
想现场构建才把 `build: .` 用上（`docker compose up -d --build`），见 §七 与 §八的说明。

看到 `服务启动 http://0.0.0.0:8080` 即成功。浏览器打开 `http://NAS的IP:8080`
（IP 在 控制面板 → 网络设置 → 网络连接 查看）。

### 3. 资源与备份

- 容器限制：2 核 / 1G 内存，实测空闲约 80MB。
- 数据全部在 `./server/data`：
  - `app.db` — SQLite 数据库（运行时旁边还会有 `app.db-wal` / `app.db-shm`，
    这是 WAL 模式的正常产物，**打包备份时一并带上或先停容器**）
  - `images/年/月/日/` — 成品图与缩略图
  - `backups/` — 每天 03:30 自动热备（gzip，默认保留最近 10 份）。**建议按 3.2
    改到第二块盘**，并用 `BACKUP_KEEP` 决定保留多少个恢复点
  - `reports/` — 每日日报 Markdown
- 备份验证（在 NAS 上执行，能列出文件说明 Linux 文件锁正常）：

```bash
docker exec psluyong-lite python -m server.backup --list
```

- 兜底：直接打包 `server/data` 目录即可，无需导库。

#### 3.1 图片必须有第二份（重要）

数据库每天有热备，但成品图只在 `server/data/images` 这一块盘上。盘坏、误删目录、
误格式化，图就全没了——而图才是员工一天的工作成果，库里的只是一串路径。

做法：在 NAS 上建一个备份共享目录（最好在另一块盘），挂进容器，然后配两项：

```yaml
# docker-compose.yml
volumes:
  - ./data:/app/data
  - /volume2/backup/psluyong-images:/app/mirror   # 第二块盘
environment:
  IMAGES_MIRROR_DIR: /app/mirror
```

```bash
# .env
IMAGES_MIRROR_DIR=/app/mirror
DISK_ALERT_GB=20          # 图片占用超过这个值发运维告警
```

每天 03:30 的夜间任务会做增量镜像：只拷新增/变化的文件（按大小比对，不靠时间戳），
10 个人一天几十张图是秒级完成。手动执行：

```bash
docker exec psluyong-lite python -m server.backup --mirror-images
```

未配置时启动日志会打一条 warning——不是错误，但意味着"盘坏即全丢"。

输出会列出缺失记录（record id / 日期 / 员工 / 期望路径）和前 50 个孤儿文件；
缺失原图时退出码为 1，方便挂到外部监控上。

#### 3.2 备份目录独立到第二块盘（版本化快照，多个恢复点）

默认备份写在 `data/backups/`，和数据库、成品图在同一块盘。整盘坏掉时
"库和它的备份一起没"——等于没备。**推荐把备份目录放到另一块盘**：

```yaml
# docker-compose.yml
volumes:
  - ./server/data:/app/data
  - /volume2/psluyong-backup:/app/backup   # 第二块盘 / 另一个存储池
environment:
  BACKUP_DIR: /app/backup
  BACKUP_KEEP: 30        # 保留最近 30 份（每天一份 ≈ 一个月恢复点）
```

```bash
# 首次建目录时改一次属主（容器以 UID 1000 运行，见部署包 0-操作步骤）
sudo mkdir -p /volume2/psluyong-backup
sudo chown -R 1000:1000 /volume2/psluyong-backup
```

- 每份是独立带时间戳的 `.db.gz`（如 `app-20261112-033000-1234abcd.db.gz`），
  不是覆盖式；恢复点数量由 `BACKUP_KEEP` 决定，按文件时间保留最近 N 份。
- 每天 03:30 自动一份，落盘前过 `PRAGMA integrity_check`，坏备份不会留在目录里。
- 验证：`docker exec psluyong-lite python -m server.backup --list` 能看到多份。
- 图片是 3.1 的增量镜像，和数据库快照互相独立：库回到昨天、图仍是最新全量，
  不会因为恢复库而丢图。

**这只是"同机备份"，残余风险要说清楚：**

| 场景 | 能否恢复 | 原因 |
|---|---|---|
| 误删几条记录 / 库损坏 | 能，回到最近一份快照 | 快照与时间点都在 |
| 误删整个 `data` 目录 | 数据能（图靠 3.1 镜像） | 快照里只有库，图不在库内 |
| 误删整个备份目录 | **不能** | 恢复点被一起删掉了 |
| 整机故障 / 两块盘同时坏 | **不能** | 没有异地副本 |
| 勒索软件加密整机 | **通常不能** | 挂载中的备份目录同样可被加密 |

要覆盖后三类只能做**异地备份**（另一台 NAS 或云对象存储）。本方案按要求把备份
留在 NAS 内，**不要在上线材料里说成"已具备容灾"**。以后加异地时，把远端目录
挂进来复用同一个 `BACKUP_DIR` 同步即可，代码不用改。

#### 3.3 容器日志限流

compose 里已经写好 `logging: max-size 10m / max-file 3`。缺了这段，json-file 驱动
会无限增长，NAS 系统盘被写满会连带其它容器一起挂，而且没有任何提示。

#### 3.4 运维告警

以下四类问题原来只写日志（日志一轮转就消失），现在会推到日报群：

| 场景 | 触发 |
|---|---|
| 数据库备份失败 | 夜间任务异常 |
| 图片镜像失败 | 单张复制失败或目录不可写 |
| 图片占用超阈值 | 超过 `DISK_ALERT_GB` |
| 定时日报推送失败 | 配了推送通道但推送未成功 |

```bash
# .env
ALERT_ON_OPS_FAILURE=1    # 关掉就只记日志
```

运维告警与"员工录用失败"是两条独立通道，各自的节流互不影响（运维 5 分钟，
失败告警按 `ALERT_MIN_INTERVAL_S`）。

**建议再配一条独立 webhook**（飞书/企业微信/钉钉机器人，或任意接收 JSON 的地址）。
默认告警走日报通道：通道没配、凭证失效、端点变更时，"日报推不出去"
这件事本身也发不出去，恰好静默。webhook 与日报通道不同源，任一通道成功即算告警送达：

```bash
# .env
ALERT_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/xxxx
ALERT_WEBHOOK_TYPE=feishu   # generic / feishu / wecom / dingtalk
```

- 只配 webhook、不接日报通道也可以：告警照常出去（`REPORT_SENDER` 只影响日报/失败告警）。
- 两条腿都配时会在本地日志分别记录结果；一条失败不影响另一条。
- `ALERT_WEBHOOK_TYPE=generic` 时按原样 POST JSON（字段：`kind` / `title` / `detail` / `at`）。
- 网络抖动会重试 2 次（2s / 5s）；4xx 不重试（地址或格式错，重发也一样）。
- 没配 webhook 且日报通道也没接时，只写 `data/logs/ops-alerts.jsonl`，不报错。

另外建议用 NAS 自带监控或 Uptime Kuma 盯 `http://NAS的IP:8080/health/ready`：
容器整个挂掉时，服务内部的告警也发不出去。

#### 3.5 必须单进程运行（重要）

**这套服务只能开一个进程。** 不要 `docker compose up --scale server=2`，不要在两台
机器上挂同一个 `data` 目录跑两份，也不要前面挂个多副本的反代让两台各自跑调度器。

原因很具体——日报的"今天推过没有"是「读标记 → 发消息 → 写标记」三步，中间没有锁
（`bot/report_store.py`）。两个进程同时走到 18:00，都会读到 `pushed=false`，于是群里
收到两条一模一样的日报；夜间备份同理，会往 `backups/` 写两批 `.gz` 再互相挤掉，
图片镜像也会两个进程抢同一批文件。所有状态都在本地 SQLite + 数据目录里，没有
任何跨进程协调机制。

**服务会自己发现这件事**（2026-10-25 起）：

- 启动时在 `data/run/instance.lock` 上加一把文件锁，拿不到就在日志里打一条
  `WARNING`：「检测到另一份服务在运行……本服务必须单进程运行」；
- 仪表盘底部「后台服务」那一行会从绿点变黄点，文案带上同样一句；
- 拿不到锁**不会**阻止启动，也不会让它不推日报——多推一条群消息远好过服务起不来。
  判定只是提醒，不改变任何行为。

看到这条警告怎么办：

```bash
# 1. 看是谁占着（cat 得到持有者的 pid / 主机名 / 时间）
cat /volume1/docker/psluyong-lite/data/run/instance.lock
# 2. 确认是不是自己多开了
docker ps --filter name=psluyong    # 有没有第二个容器
# 3. 只该留一个；确认后把多出来的停掉
```

两点例外，都不会影响功能：两份副本不共享 `data` 目录时根本碰不上（也就不会重复
推送）；`data` 落在 NFS/SMB 上时网络文件系统的锁语义不保证，可能探不出来、也可能
每次都警告——后者按上面三条确认一遍即可，不影响服务。

> 以后真要多副本：先加锁选主（谁拿到锁谁跑调度器，其余只服务 HTTP），再做。当前
> 规模（一台 NAS、一个容器）没有这个收益，所以只做检测 + 文档约束。

#### 3.6 回收站保留期清理（含图片）

后台"删除"记录是软删除（进回收站，可一键恢复），数据会一直留在库里。下面这个
任务负责把**超过保留期**的软删除记录连同原图/缩略图一起真正删掉：

```bash
# .env
RETENTION_DAYS=90       # 超过 90 天才清理；0 = 关闭自动清理（只软删除，永不物理删）
RETENTION_HOUR=3
RETENTION_MINUTE=50     # 每天 03:50，排在 03:30 备份之后
```

- 只碰 `is_deleted=1` 且 `deleted_at` 早于截止时间的记录；正常记录、未到期的回收站
  内容一律不动。`deleted_at` 为空的历史脏数据不猜着删。
- 图片在数据库提交后逐个删除；单个文件删失败只记日志，不把记录留在库里反复重试。
- 关掉（`RETENTION_DAYS=0`）后调度器不会注册这个 job，回收站只增不减。
- 清理量、失败情况会进运维告警（`kind=retention`）。想先看看会删多少，可在
  测试库上把 `RETENTION_DAYS` 调小跑一次夜间任务，别直接在生产上调到 0 以下。
- **备份里仍保留清理前的快照**：`BACKUP_KEEP` 份之内的旧数据还能从 `.db.gz` 找回，
  超过备份保留期就彻底没了。这两个保留期要一起看。

### 4. 从 Windows 开发机迁移数据（可选）

全新部署跳过本节。如果开发机上已有记录和图片要带到 NAS：
库里 `image_path` / `thumb_path` 存的是**绝对路径**，跨机器拷贝后不会
自动跟随，需要在 NAS 上做一次路径重写：

1. 停掉两边服务，把整个 `server/data` 目录原样拷到 NAS 的项目目录；
2. 在 NAS 上执行（SSH 进 NAS 后）：

```bash
docker exec -i psluyong-lite python - <<'PY'
import sqlite3
conn = sqlite3.connect('/app/data/app.db')
old = 'E:\\psluyong-lite\\server\\data'  # 开发机上的路径前缀，按实际改
new = '/app/data'
for col in ('image_path', 'thumb_path'):
    conn.execute(
        f"UPDATE records SET {col} = REPLACE(REPLACE({col}, ?, ?), '\\', '/')"
        f" WHERE {col} LIKE ?",
        (old, new, old + '%'),
    )
conn.commit()
print('路径重写完成')
PY
```

3. 重启容器，在后台抽查几条记录的缩略图和原图能正常打开。

### 5. 外网访问：经反代 / UGREENlink 接入

> 当前运维口径是**经反代/隧道接入**（绿联 NAS 自带的 UGREENlink 是一类可选实现）。
> 下面的配置是接入的必要条件，不是可选优化。
>
> **未核实项**：UGREENlink 具体用什么链路加密、有没有访问白名单、默认暴露哪些端口，
> 本仓库没有也无法验证。以下按"需要你到 NAS 侧确认"处理，不要当成已证实的事实。

#### 5.1 应用侧必须改的三项

```bash
# .env
TRUST_PROXY=1          # 信任反代传来的 X-Forwarded-For / X-Forwarded-Proto
TRUST_PROXY_HOPS=1     # 从外到内的代理层数；UGREENlink 直连反代时就是 1
FORCE_HTTPS=1          # 让登录 Cookie 带 Secure，并下发 HSTS
```

- **`TRUST_PROXY` 不配的后果**：服务看到的 `remote_addr` 永远是反代的内网地址
  （`127.0.0.1` / `172.x`），于是登录限流、审计日志里的 IP、失败告警的"谁在提交"
  全是同一个假地址——有人撞库时限流打在反代上，真实客户端不受限。
- **代理层数填错的后果**：多填一层，客户端就能用伪造的 `X-Forwarded-For`
  冒充任意 IP 绕过限流；少填一层，拿到的还是反代地址。只挂一层就填 1。
- **直连（没有反代）时不要开** `TRUST_PROXY`，否则同网段任何人都能伪造来源 IP。
- 验证：重启后登录后台 →「审计日志」应显示**员工机器的真实 IP**；再用错误密码
  连续登录触发限流，确认被拦的是这个 IP，而不是 `127.0.0.1`。

#### 5.2 反代必须配的上传上限

服务端 `MAX_UPLOAD_MB` 默认 64，反代默认上限（nginx 系默认 1MB）会先把请求挡掉，
客户端只会看到 413，连服务端的"超过大小限制"提示都拿不到。

```nginx
client_max_body_size 70m;   # 64MB 上限 + multipart 表单开销，留 6MB 余量
proxy_read_timeout 120s;    # 生成图较大时上传/回执别被 60s 掐断
proxy_request_buffering off;
```

改完在反代侧验证一次：传一张 65MB 的图，应收到服务端的 413 JSON
（而不是反代自己的 413 HTML 页）。

#### 5.3 TLS / HTTPS 前提

- 对外入口必须是 **HTTPS**（UGREENlink 若只提供 HTTP，就先不要在公网启用；
  账号密码和 API Key 都是明文提交）。
- 证书、域名、端口映射由 NAS 侧提供；本仓库不生成证书，也不假设证书已验证。
- 启用 HTTPS 后 `.env` 必须同时设 `FORCE_HTTPS=1`，否则 HSTS 与 Secure Cookie
  都不会生效。
- 反向代理应传递 `X-Forwarded-Proto: https`；否则服务端会以为自己在 HTTP 上，
  某些跳转和 Cookie 判定会退化。

#### 5.4 只暴露必要路径

- 对外只需 `/`（登录与后台页面）、`/api/`（客户端接口）、`/health`（探活）。
- **不要**把 `/app/data`、备份目录、`/static` 之外的调试路径映射出去；
  容器只需要暴露 8080 一个端口。
- 反代层建议只放行上面三类路径，其余返回 404——即使以后新增了内部端点，
  也不会因为"默认全放行"直接暴露到公网。

#### 5.5 访问控制与最小权限

- 后台只有管理员账号；**员工不应拿到管理员口令**，员工客户端只用 `API_KEY`。
- 管理员账号一人一个，不要共用；离职当天停用/改密（当前没有后台账号管理页，
  见 §7 的 `reset-password` 与"建第二个管理员"命令）。
- UGREENlink 若提供访问白名单/二次验证，优先启用；具体开关位置与行为需要
  在 NAS 侧确认，本仓库不代为假设。

#### 5.6 到 NAS 侧必须确认的开关（未确认就别开公网）

逐项打勾后再启用外网访问：

- [ ] 链路是 HTTPS，且证书与访问域名匹配（不是"浏览器点继续"那种）
- [ ] NAS 侧实际暴露的端口范围（只映射反代入口，不要额外映射 8080）
- [ ] 是否有 IP/地区访问白名单，能否只放行公司出口 IP
- [ ] 是否强制登录 NAS 账号后才能进入该入口
- [ ] 外网访问日志在哪看、保留多久（出事要能追）

**若跳过这些直接把 8080 映射到公网**：整套后台（含全部员工记录与图片）就暴露在
扫描器面前，唯一的门槛是管理员密码和全公司共用的 `API_KEY`；没有 TLS 时两者
都是明文。这不是"风险略高"，而是等同于把数据库公开。

#### 5.7 出站访问（接入推送通道时才需要）

| | 方向 | 说明 |
|---|---|---|
| UGREENlink / 反代 | **入站**：外部访问 NAS | 域名、端口、证书，由 NAS 侧配 |
| 推送通道 / 告警 webhook | **出站**：NAS 主动访问对方 | 只需容器能出网；若对方有 IP 白名单，填 NAS 的**出口公网 IP** |

- 开了 UGREENlink **不会**改变 NAS 访问外网时的出口 IP。
- 如果以后把 NAS 的出站流量接进代理/隧道（VPN、公司统一出口），出口 IP 会变；
  对方有白名单时要同步更新，否则推送会失败。
- 查出口 IP（精简镜像没有 curl，用 python）：
  `docker exec psluyong-lite python -c "import urllib.request;print(urllib.request.urlopen('https://ifconfig.me',timeout=10).read().decode())"`

### 6. 数据库并发（WAL 与网络盘）

默认 `SQLITE_JOURNAL_MODE=WAL`：读写不互斥，多线程下不会再偶发
`database is locked`，是 8 线程 waitress + 多人同时提交的正确配置。

但它有一个前提——**数据库必须在本地磁盘上**。WAL 依赖共享内存文件
`app.db-shm`，在 NFS / SMB 网络共享上行为不可靠（可能出现读不到最新数据）。
`./server/data` 是 NAS 本地卷，默认没问题；如果你把 data 目录改成了挂载
的网络共享，请在 `.env` 里改成：

```bash
SQLITE_JOURNAL_MODE=DELETE
```

判断当前生效的模式：

```bash
docker exec psluyong-lite python -c "
from server.app import create_app
from server.app.db import db
from sqlalchemy import text
app = create_app()
with app.app_context():
    print(db.session.execute(text('PRAGMA journal_mode')).scalar())
"
```

输出 `wal` 即正常。

---

## 二、员工客户端（Windows）

### 开发调试

```bash
cd client
npm install
npm run tauri:dev
```

Rust 外壳会自动拉起 Python sidecar（`python -m client.sidecar.server`）。
若本机 python 不在 PATH，设置：

```bash
set PSLUYONG_PYTHON=C:\path\to\python.exe
set PSLUYONG_REPO_ROOT=E:\psluyong-lite
```

依赖注意：员工机需要 pywin32（COM 调 Photoshop 用），已写在
`requirements.txt` 里（Windows marker），在员工机执行一次
`pip install -r requirements.txt` 即可，Linux 上会自动跳过。

### 打包 sidecar

```powershell
# 需要先装：pip install pyinstaller
powershell -ExecutionPolicy Bypass -File scripts\build_sidecar.ps1
```

产物 `client/src-tauri/sidecar-dist/psluyong-sidecar.exe`，会被 Tauri 一并打进安装包。

### 打包安装包

```bash
cd client
npm run tauri:build
```

产物在 `client/src-tauri/target/release/bundle/nsis/`，双击安装即可。
正式发布不靠开发机手工打，走 CI 产物（见 §八）。

### 安装包签名与自动更新（当前兜底方案）

**现状：安装包没有代码签名证书，也没有启用自动更新。** Windows 安装时会弹出
蓝色 SmartScreen「未知发布者」，这是预期现象，不代表安装包被篡改。

没有证书期间的人工升级 SOP（**兜底，不是推荐方案**）：

1. 从 CI 产物（或发布页）下载带版本号的安装包，核对同一页面给出的 SHA256
   （安装包名取自 `tauri.conf.json` 的 productName，实际文件名以 CI 产物为准）：

   ```powershell
   certutil -hashfile "期刊录用助手_<版本>_x64-setup.exe" SHA256
   ```

2. 让员工先从托盘退出客户端，再运行新安装包覆盖安装。配置在
   `%APPDATA%\psluyong-lite`，覆盖安装不会丢；`data` 在 NAS 上，不受影响。
3. 首次启动确认版本号、服务器地址仍在，并生成一张图验证。
4. 需要回滚时直接装回上一个版本的安装包，不需要卸载。

> 正确方案是采购代码签名证书（EV 证书可免 SmartScreen 警告）并接入 Tauri
> updater，证书归属与私钥保管方式**尚未确定**，所以代码里没有启用任何自动
> 更新逻辑。在此之前不要对外声称"安装包已签名/可自动升级"。

### 员工机器前置条件

| 项 | 要求 |
|---|---|
| 系统 | Windows 10 / 11（64 位） |
| Photoshop | 已安装且能正常启动；建议生成前先手动打开 |
| 字体 | 模板用到的字体必须已安装，否则生成会告警"字体不可用" |
| 网络 | 能访问 NAS 的 8080 端口 |

高 DPI：WebView2 会跟随系统缩放，1080P / 2K / 4K 与 125% / 150% / 200% 都无需额外配置。

### 配置文件在哪、坏了怎么办

员工的所有设置（服务器地址、API Key、姓名、模板目录、窗口位置）都在
`%APPDATA%\psluyong-lite\config.json`。这个文件**不需要手工编辑**，只需要知道它出事时会怎样：

| 现象 | 实际发生了什么 | 员工要做什么 |
|---|---|---|
| 弹一次「配置文件损坏…」提示，其他一切正常 | 文件被写坏（断电/杀软/手工改），客户端已从 `config.json.bak` 自动恢复 | 不用管，关掉提示即可；保险起见去「设置 → 账号」看一眼地址和 Key 还在不在 |
| 弹「…没有可用备份，已重置为默认值」，且底栏一直显示"服务器离线" | 文件坏了且备份也没有（多半是第一次就坏了），只能用默认值启动 | **重新填服务器地址和 API Key**（设置 → 账号），保存后底栏应恢复"在线" |
| 保存设置时提示「配置文件暂时被占用，本次不写入，请稍后重试」 | 杀毒软件/备份软件正占着这个文件；客户端**故意不写**，避免用默认值覆盖真配置 | 等几秒再点保存；反复出现就把 `%APPDATA%\psluyong-lite` 加进杀软白名单 |

出事的原文件会以 `config.broken-<日期>-<时间>.json` 留在同一目录，不要删——报障时连同它一起发给运维，能直接看出里面还留着哪些值。同目录的 `config.json.bak` 是上一版配置，恢复时会自动读取。

### 生成完了但后台查不到这条记录，怎么查

客户端不会让记录掉在"没人看"的空档里：生成的终态一落盘，就由 sidecar 自己去结算
（报给服务器，报不上去就进离线队列），前端轮询、后台每 15 秒扫一遍、下次启动对账
走的是同一段逻辑。所以正常情况下列表里不会少记录。真少了，按顺序看：

| 现象 | 实际发生了什么 | 怎么办 |
|---|---|---|
| 主窗底栏显示「待补报 N 次」 | 结算连续失败（磁盘满 / 本地服务异常），图在输出目录、记录还没落地 | 客户端会继续重试；先看输出目录磁盘是否满，再把 `%APPDATA%\psluyong-lite\logs\sidecar.log` 发给运维 |
| 底栏显示「待补传 N 条」 | 记录已在本地队列里，只是服务器没连上（或 Key/地址错） | 修好网络/配置后自动补传，也可点「立即补传」 |
| 底栏显示「其中 N 条因配置受阻」 | 服务器 401/403/404：Key 轮换没同步或地址填错 | 去「设置 → 账号」核对，改对后自动补传 |
| 连底栏都没有，但输出目录里有图 | 这条任务在结算前就被删了（正常情况下不会：看 `logs\sidecar.log` 有没有「任务结算失败」） | 把该目录下的图、`logs\` 一起打包给运维补录 |

排障时可以直读现场：`%APPDATA%\psluyong-lite\executions\<任务id>\` 下
`status.json` 是 worker 的终态、`result.json` 是"已结算"标记（有它就说明服务器或队列
已经收下了）。有 `status.json` 却没有 `result.json`，就是下一次启动会被自动补报的那一条。

---

### 生成失败，提示「成品几乎是纯色 / 尺寸与模板不一致 / 文件不完整」，怎么查

客户端不在"PS 说成功"就交差：图先写到临时名，再拿 Pillow 真读一遍，四类假成功都拦下来：

| 现象（员工看到的） | 实际发生了什么 | 怎么办 |
|---|---|---|
| 「成品尺寸 400×300 与模板 800×600 不一致」 | 模板 PSD 被改过（裁切/改画布）或导出设置被改；留了证据图 `X.校验未通过.jpg` | 打开那张证据图看：内容对但尺寸小 → 模板画布被改过，重新上传模板；内容也不对 → 让员工把模板 PSD 发给你 |
| 「成品几乎是纯色（文字或图层没渲染出来）」 | 文字层被隐藏/锁住、字体缺失导致渲染空、或导出的画布选错了 | 同上，打开 `X.校验未通过.jpg` 核对；若模板本身没问题，查 PS 里字体是否装齐 |
| 「导出文件不完整或不是有效图片（PS 在保存过程中被中断）」 | 员工点了「取消生成」正好撞上 SaveAs，或 PS 自己崩了。这类文件已**直接删除**，输出目录里不会留 | 重试一次即可；同一台机器反复出现就查 PS 暂存盘 |
| 「模板色彩模式不是 RGB（4），已转成 RGB 导出…」 | 不是失败，是 warning：CMYK 模板被转成 RGB 了，颜色会有细微差异 | 要严格还原颜色就让设计把模板存成 RGB/8bit 再上传 |
| 输出目录里出现 `X.psluyong-tmp.jpg` | 导出中途进程被杀（客户端崩溃/任务管理器结束），临时文件没来得及改名 | 不用管：一小时后下次生成会自动清理；急着交付就手动删掉，那不是成品 |

顺带说明为什么临时文件叫 `.psluyong-tmp.jpg` 而不是 `.part`：PS 是按扩展名决定存什么格式的，
去掉 `.jpg` 它会存成裸文件或直接报错。

---

## 三、日报与推送通道

日报每天 `DAILY_REPORT_HOUR:MINUTE` 生成，存档在 `data/reports/`，后台
「每日日报」页可查看、下载、重推。

本项目**不内置任何推送通道**：没接通道时日报只生成、不外发，仪表盘那一行是
灰色「未配置推送通道」——这是正常状态，不是故障。

### 1. 需要外发时接入通道

实现 `bot/notifier.py` 的 `Sender`（`name` / `config_problem` / `send_text`），
在服务启动时 `notifier.register(你的通道)`，再把 `.env` 的 `REPORT_SENDER`
填成该通道名。日报与告警代码不用改；通道内部自己处理鉴权和重试。

通道失败不会影响日报存档：结果会写进当天的 `status.json`，徽标显示「未推送」并带原因。

### 2. 运维告警走独立 webhook

`ALERT_WEBHOOK_URL` / `ALERT_WEBHOOK_TYPE`（generic / feishu / wecom / dingtalk），
与日报通道不同源，任一通道成功即算送达：

```bash
ALERT_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/xxxx
ALERT_WEBHOOK_TYPE=feishu
```

没有通道时告警只落 `data/logs/ops-alerts.jsonl`，不报错。

### 3. 快报与终版

| 时点 | 内容 | 什么时候生成 |
|---|---|---|
| 当天 18:00（`DAILY_REPORT_HOUR`） | 当日快报 | 每天固定生成 |
| 次日 08:30（`REPORT_FINAL_HOUR`） | 昨天**终版**，含 18:00 之后补录的记录 | **只在数据变了时**才生成 |

终版顺带兜住"18:00 服务没起来"的情况（APScheduler 的重启补跑只对"进程还活着"
有效）。巡检还会往前看 `REPORT_MISS_LOOKBACK_DAYS` 天，发现该有日报却没生成
成功的日子就发运维告警（列出日期）。

排障对照：

| 现象 | 原因 | 处置 |
|---|---|---|
| 仪表盘日报一行是灰点 | 没接推送通道 | 正常；需要外发时按第 1 节接入 |
| 第二天中午既没终版也没告警 | 容器在 08:30 之前被重启过、或 `ENABLE_SCHEDULER=0` | 看容器日志有无「日报终版巡检」；手动重推 |
| 收到「有 N 天日报没推送成功」告警 | 那几天通道不通 | 按告警里的日期逐个重推 |
| 徽标显示「未推送」并带原因 | 通道返回失败 | 按 `status.json` 的 message 排查通道侧 |

### 4. 失败即时告警

录用失败**立刻**推一次，不等当天日报——失败意味着员工白跑一趟 PS：

```bash
ALERT_ON_FAILURE=1       # 1=开 0=关
ALERT_MIN_INTERVAL_S=5   # 最小间隔：批量失败不会把通道刷爆
```

告警内容：员工/模板/稿件/失败原因/时间。推送失败不影响记录本身
（记录已落库，本地 `data/logs/ops-alerts.jsonl` 仍有流水）。

## 四、上线检查清单

**先跑脚本，再勾这个清单。** 下面这份是给"人"看的版本；其中凡是机器能判的，都做成了
`scripts/preflight_check.py`，有 FAIL 就是退出码 1，可以直接挂在 CI 或部署前置闸门上：

> 灰度当天（3 人灰度 → 全量）的放行条件、图片第二份的三层验收与证据包格式、
> 全量前 5 项阻塞跟踪表，见 [GRAY-RELEASE-DAY.md](GRAY-RELEASE-DAY.md)——
> 本清单是它的子集与底座。

```bash
.venv/Scripts/python.exe scripts/preflight_check.py                              # 表格
.venv/Scripts/python.exe scripts/preflight_check.py --base-url http://NAS:8080    # 顺带探就绪探针
.venv/Scripts/python.exe scripts/preflight_check.py --json | jq '.failed'         # 给 CI
```

三态，含义别混：

| 结果 | 含义 | 怎么办 |
|---|---|---|
| `通过` | 机器验过，确实如此 | — |
| `不通过` | 机器验过，确实不行；**退出码 1** | 按 `→` 后面的提示修，别绕过 |
| `需人工` | 机器判不了（要么服务没起，要么本来就靠人看） | 就是下面清单里剩下的那些，逐个勾 |

> 把 `需人工` 当 `不通过` 会让闸门天天响，人就学会"跑不过也照上"——那闸门就白做了。
> 反过来，把 `不通过` 当 `需人工` 放过去，就等于没这道闸门。

脚本判不了、必须人看的：

- [ ] 镜像加速已配（Docker → 镜像 → 设置 → 加速器配置）
- [ ] 【Docker】→【容器】里 psluyong-lite 状态为「运行中」
- [ ] 已用管理员登录，改掉默认密码
- [ ] 至少上传 1 个模板，并在客户端成功出过 1 张图
- [ ] **生成完立刻关掉客户端再重开**，后台仍能查到那条记录（验的是"关窗也补报"这条路）
- [ ] 用本机真实模板出过 1 张图，输出目录里**只有** `作者_标题.jpg`（不该有 `.psluyong-tmp` 或 `.校验未通过`）
- [ ] 员工机器的 PS 版本已确认（不同版本 COM 行为略有差异）
- [ ] `server/data` 已纳入 NAS 定时备份
- [ ] 容器日志已限流（compose 里的 `logging` 段），`docker logs` 不会无限长
- [ ] 运维告警能收到：手动删掉一个备份文件后跑一次 `python -m server.backup` 验证
- [ ] 后台「操作日志」页能看到本次登录记录
- [ ] `ENABLE_SCHEDULER=1`，且「每日日报」页能看到当天日报
- [ ] **只有一个容器在跑**：`docker ps --filter name=psluyong` 只有一行，且启动日志里
      没有「检测到另一份服务在运行」（多副本会重复生成日报，见 §3.5）
- [ ] 没有接入推送通道时，仪表盘日报一行是灰色「未配置」（正常状态，不是故障）
- [ ] 上线前已记录本次镜像 tag：`docker images psluyong-lite`（回滚要用，见第五节）
- [ ] **每月一次恢复演练**：`docker exec psluyong-lite python -m server.backup --restore <最近一份备份文件> --rehearse` 输出「彩排通过」且打印各表行数——只校验不落盘，练的是"备份真的能恢复"（步骤见第五节 5.3）
- [ ] **员工手册已发到每个人手上**（[员工手册.md](员工手册.md)），并确认他们知道「设置 → 高级 → 导出诊断包」在哪

### 4.1 员工报障：先要诊断包

员工说"传不上去 / 出不了图"时，第一句就要求他导诊断包，不要隔空问日志：

> 设置（右上齿轮）→ **高级** → **「导出诊断包」**

sidecar 会打一个 zip 存到 `%APPDATA%\psluyong-lite\diagnostics\` 并打开所在文件夹。里面有：

| 文件 | 内容 |
|---|---|
| `README.txt` | 这个包怎么读、里面有什么、哪些字段已脱敏 |
| `meta.json` | 客户端版本、机器名、导出时间、路径、Python/PS 版本 |
| `config.sanitized.json` | 完整配置，**`api_key` 已替换成 `***已隐藏（原长度 N）***`** |
| `server_health.json` | 服务端 `/health/ready` 的原始返回；探不到时记 `error` 而不是抛异常 |
| `logs/*.log` | 运行时日志（每份只取**尾部 300 行**） |
| `logs/crash-*.txt` | 最近 3 份崩溃转储 |
| `executions/*` | 最近 **5 次**生成的 `params` / `status` / `result` |

任一项取不到都只降级、不中断出包（配置坏了也要能出包，那正是最需要它的时候）。
整个包上限 8MB。**可以直接让员工发群里**——密钥已经抹掉了。

几个常见读法：

- `server_health.json` 里是 `"status_code": 502` 加一段英文 `raw` → 是**代理**回的，不是服务端。看 `client/sidecar/net.py` 的注释，内网请求已强制绕开环境代理；若仍出现，查那台机器上是否有人改回了裸 `requests`
- `config.sanitized.json` 里 `server_url` 指向一个已经不存在的 IP → 换服务器后没同步
- `executions/` 里最后一条 `result.json` 是 `failed` 且 `error` 提到占位符 → 模板被人改过，不是客户端问题

脚本判不了的还有一条：`需人工` 里的「就绪探针」如果不加 `--base-url` 会一直是 `需人工`——那是故意的，脚本不替服务端的健康负责。

---

## 五、回滚

> 前提：镜像按 git 短 SHA 打了 tag（见 5.1）。回滚分两条链路：**应用**回退镜像 tag，
> **数据**回退备份文件，两条互不绑定——镜像回退不动数据，数据回退不动镜像。

### 5.1 镜像版本化（打 tag 规范）

两份 compose（根 `docker-compose.yml`、`deploy/nas/docker-compose.yml`）的镜像名统一为参数化写法：

```yaml
image: ${PSLUYONG_IMAGE:-psluyong-lite}:${PSLUYONG_IMAGE_TAG:-latest}
```

> **推荐用 §八 的 CI 产物**：`PSLUYONG_IMAGE=ghcr.io/<owner>/psluyong-lite`，
> tag 是版本号或 `sha-<短SHA>`，NAS 只 pull 不 build。下面两种是开发机/离线时的做法。

- **本地构建时**用 git 短 SHA 作 tag（一个 tag 对应一个可复现的提交）：

```bash
PSLUYONG_IMAGE_TAG=$(git rev-parse --short HEAD) docker compose up -d --build
```

- UGOS 图形界面传不了命令行变量时，在项目目录的 `.env` 里加一行即可——compose
  自动读同目录 `.env` 做变量替换，界面部署同样生效：

```bash
# .env
PSLUYONG_IMAGE_TAG=a1b2c3d
```

- 不设 `PSLUYONG_IMAGE_TAG` 时退化为 `latest`，与旧部署完全兼容（不改 `.env` 也不会挂）。
- 构建后确认 tag：`docker images psluyong-lite`。**每次上线前记下当前可用 tag**，
  正常状态下应能看到新旧 tag 并存（回滚就是靠旧 tag）。

### 5.2 应用回滚（回退镜像）

1. 先定目标 tag：`docker images psluyong-lite --format '{{.Tag}}'`（取上一个可用的短 SHA）。
2. 本地还留着旧镜像时，**直接指定旧 tag 重新起容器**（不重新构建，秒级回退）：

```bash
PSLUYONG_IMAGE_TAG=<旧短SHA> docker compose up -d
```

UGOS 图形界面：把 `.env` 里的 `PSLUYONG_IMAGE_TAG` 改成旧短 SHA → 项目 → 重启。

3. 旧镜像已被清理时，检出旧提交重新构建：

```bash
git checkout <上一个可用提交>          # 或 git revert <坏提交>
PSLUYONG_IMAGE_TAG=$(git rev-parse --short HEAD) docker compose up -d --build
git checkout main                      # 回到原分支
```

4. 验证：`/health/ready` 返回 200、管理员能登录、「每日日报」页正常。
   仍不对就再往前退一个 tag——**不要在现场改代码**。

> 镜像回滚只换代码不换数据：`server/data`（NAS 包为 `data/`）是独立数据卷，
> 换 tag 不影响库和图片。若坏版本已经写坏了数据，走 5.3。

### 5.3 数据库回滚（恢复备份）

能力都在 `python -m server.backup`（参数以 `python -m server.backup --help` 为准：
`--list` / `--restore FILE` / `--rehearse` / `--keep N` / `--mirror-images`）：

```bash
# 1. 看有哪些备份（文件在 /app/data/backups/，每天 03:30 自动一份）
docker exec psluyong-lite python -m server.backup --list

# 2. 彩排：解压 + PRAGMA integrity_check + 核心表校验 + 打印各表行数，
#    全过才打印「彩排通过」——不写任何文件，随时可跑
docker exec psluyong-lite python -m server.backup \
    --restore /app/data/backups/<文件名>.db.gz --rehearse

# 3. 上一步通过后才做真实恢复
docker exec psluyong-lite python -m server.backup \
    --restore /app/data/backups/<文件名>.db.gz

# 4. 重启容器让服务重新打开库（恢复执行时旧进程仍握着旧库的文件句柄）
docker compose restart server
# UGOS 图形界面：Docker → 项目 → psluyong-lite → 重启
```

- 恢复前会自动把当前库留档为 `app.db.pre-restore-<8位>`；恢复出错就停容器、
  把留档文件改回 `app.db`，即回到恢复前状态。
- 彩排（`--rehearse`）与真实恢复用同一条命令，只差最后一个参数——每月演练
  （上线检查清单最后一项）跑的就是它。
- **兜底**：整库恢复不了时，停容器后直接还原 `server/data`（NAS 包为 `data/`）
  整个目录，`app.db-wal` / `app.db-shm` 一并删掉，再起容器。

---

## 六、两份 Dockerfile / 两份 compose 配置差异对照（漂移收敛记录）

四份部署配置 = 根 `Dockerfile` + `deploy/nas/Dockerfile.lean` + 根 `docker-compose.yml` +
`deploy/nas/docker-compose.yml`。**改任何一份之前先查本表**，防止只改一半又造新漂移。

| 维度 | 根（仓库直部） | deploy/nas（package_nas 打包） | 处置 |
|---|---|---|---|
| 构建上下文 | 仓库根，`build: .`，Dockerfile/源码齐全 | **本目录无 Dockerfile 与源码，直接 `up --build` 必失败**；须在仓库根 `python scripts/package_nas.py` 打包，zip 根目录才是完整上下文 | 保留差异 + 两边都写明（compose 头注释、包内 `0-操作步骤.txt` 第九节） |
| pip 源 | 官方 pypi.org | 仅清华源（国内实测 pypi 仅 13.8 kB/s，SQLAlchemy 直接超时） | 功能性差异，保留 |
| apt 依赖 | 装 `curl` + libjpeg/zlib/tzdata | 不跑 apt（Pillow manylinux wheel 自带 libjpeg/zlib，tzdata 由 pip 包提供） | 功能性差异，保留 |
| healthcheck 探针 | `curl -fsS /health/ready` | `python -c urllib`（精简镜像里没有 curl） | 功能性差异，与上一行绑定，保留 |
| 运行身份 | `USER appuser`（1000），最小权限 | `USER appuser`（1000），**已收敛**：原 `user: "0:0"` + 启动 `chmod -R 777` 已删除 | **已修复**。两份都按 UID 1000 运行；bind mount 目录需在首次部署时 `chown -R 1000:1000 data`（一次性，compose 注释里写了命令）。代价是 NAS 图形界面部署也要先改属主，见第 1 节 |
| 数据卷 | `./server/data:/app/data` | `./data:/app/data` | 功能性差异保留（zip 根目录即项目目录，目录结构不同） |
| ENABLE_SCHEDULER | `${ENABLE_SCHEDULER:-1}`（environment 显式声明） | 原先缺失 → **已补齐同款一行** | **真漂移已修复**。核实结论：`Config.ENABLE_SCHEDULER` 缺省为 1、打包出的 `.env` 也带 `ENABLE_SCHEDULER=1`，所以此前 NAS 日报并不会不跑——但缺键只是巧合兜底，两份 compose 必须同款显式声明，改默认值时才不会只影响一边 |
| extra_hosts | 无 | 无 | **已收敛** |
| 镜像 tag | `psluyong-lite:${PSLUYONG_IMAGE_TAG:-latest}` | 同左 | **已收敛为同款**（原两处写死 `latest`，即 B7） |
| 日志限流 / 资源限制 | json-file 10m×3 / 2 核 1G | 同左 | 一致，无漂移 |

## 七、密钥轮换（泄露响应）

`.env` 里这几个值一旦泄露（截图、误提交、交接不清），按下面顺序换，**换完必须重启生效**。
2026-10-24 的真实事故就是这么处理的：`.env.bak.ci`（复现「CI 没有 .env」时的备份）被
`git add -A` 带进提交并推到公开仓库；即使 force-push 重写历史，旧提交 SHA 在 GitHub 上
仍能被直接访问——**删除历史不等于止血，轮换才是**。

| 键 | 影响面 | 换的代价 |
|----|--------|----------|
| `SECRET_KEY` | 登录 session 签名 | 全员重新登录，无其它影响。最先换这个 |
| `API_KEY` | 员工客户端提交记录 | **每台员工机的客户端配置都要同步改**，否则提交 401 |
| `ADMIN_PASSWORD` | 主管后台登录 | 见下方「注意」：改 `.env` 不会改已有管理员密码，必须走 `reset-password` |
| 第三方推送凭证（如有） | 接入的推送通道鉴权 | **不能本地生成**：去对方平台后台重置，粘回配置再重启。旧值立刻失效 |

### 单 Key 信任模型（已决策，不是缺陷）

员工端**全公司共用一个 `API_KEY`**，服务端不建员工表、不区分逐人身份；员工名由
客户端自己填。这是有意接受的**内网信任模型**，后果必须写清楚：

- **谁拿到 Key 就能读全员记录**：客户端接口可拉取所有员工的记录与图片
  （按员工名筛选只是查询条件，不是权限）。Key 只发给在岗员工，不要贴群公告、
  不要写进共享文档。
- **离职流程**：离职当天 ① 轮换 `API_KEY`；② 逐台在岗员工机更新 Key。没更新的
  机器会持续 401 并堆在离线队列，补传仍失败。
- **不能当作用户级审计**：审计日志里的 IP 只能证明"这台机器提交了"，不能证明
  "是谁"。需要逐人核对时，只能靠员工名 + 机器名 + 时间人工对。
- **前提是网络边界**：这层模型成立的前提是"只有被允许的人能连到服务"。一旦把
  端口直接映射公网，Key 就成了唯一门槛（见 §5.6），必须按 §5 做反代与访问控制。

生成新值（任意 Python 3 环境）：

```bash
python -c "import secrets;print(secrets.token_urlsafe(32))"
```

### 一键轮换（推荐）

仓库自带 `scripts/rotate_secrets.py`，本地和容器里都能跑（镜像里已通过
`COPY scripts/rotate_secrets.py` 带上，发布 zip 也会打进 `scripts/`）。它做的事：
备份到**仓库外** → 只改目标行 → 原子写回 `.env` → 重置数据库里管理员的密码
（这步手工最容易漏）→ 打印新值掩码与"还要同步谁"的清单。备份目录只要指到仓库里，
它会直接拒绝执行。

```bash
# 先看计划（不落盘，顺便校验备份目录）
python scripts/rotate_secrets.py --dry-run

# 本地轮换四项
python scripts/rotate_secrets.py --backup-dir D:/psluyong-env-backups

# NAS 上（容器内跑，然后重启让 server 进程重新读 .env）
docker compose exec server python scripts/rotate_secrets.py --yes --backup-dir /tmp/env-backups
docker compose up -d
```

只换其中几项、暂时不动 `API_KEY`（避免逐台跑员工机）：

```bash
python scripts/rotate_secrets.py --keys SECRET_KEY,ADMIN_PASSWORD
```

跑完按屏幕最后那段清单去改员工客户端即可。**脚本不会替你重启服务、也不会替你
改客户端的配置**——这两件仍然要人手做。第三方推送凭证不在脚本管辖范围内
（见上表：只能去对方平台重置）。

### 手工换法（脚本不可用时）

```bash
# 1. 停服 + 备份当前 .env（备份放项目目录外，别再犯误提交的错）
docker compose down
cp .env /volume1/备份/.env.bak.$(date +%Y%m%d)

# 2. 改 .env 里对应四行（绿联文件管理默认隐藏 . 开头文件，需先开「显示隐藏文件」）
#    SECRET_KEY= / API_KEY= / ADMIN_PASSWORD=

# 3. 起服
docker compose up -d

# 4. 管理员密码必须单独重置（init_seed 只在「查无此用户」时建号）
#    镜像里已设 FLASK_APP=server.wsgi:app，容器内不用再写 --app
docker compose exec server flask reset-password --username admin --password '<新密码>'

# 5. 验证（宿主机映射端口默认 8080）
curl -fsS http://127.0.0.1:8080/health/ready
```

> **注意**：`server/app/models.py::init_seed` 只在管理员不存在时写密码，所以**只改 `.env`
> 里的 `ADMIN_PASSWORD` 对已部署的库无效**，登录仍是旧密码——第 4 步不能省。

### 账号管理（可用命令）

账号体系是「管理员 + 只读」两种角色，没有后台账号管理页面。命令必须能找到 app，
两种跑法：

```bash
# A. NAS 容器内（镜像已内置 FLASK_APP，直接写命令）
docker compose exec server flask create-user --username ops --password '<强密码>' --role admin
docker compose exec server flask reset-password --username ops --password '<新密码>'

# B. 开发机 / 没配 FLASK_APP 的环境（必须显式 --app，否则报 "Could not locate a Flask application"）
.venv\Scripts\python.exe -m flask --app server.wsgi:app create-user \
    --username ops --password '<强密码>' --role admin
```

- `--role admin` 才能进后台；默认 `viewer` 只能看，用于给第二个人开账号。
- 用户名重复会提示「用户 xxx 已存在」，不会覆盖密码——改密码用 `reset-password`。
- 建完用新账号登录一次后台确认权限，别等到出事才发现建的是 viewer。

### 员工客户端换法

改了 `API_KEY` 后，每台员工机：客户端「设置 → 服务端」的 API Key 填新值 → 保存 → 提交一条
测试记录确认不再 401。漏改的机器会持续提交失败并堆在客户端离线队列里，补传时依旧 401——
**API_KEY 要么不换，要换就一次换干净**。短期无法逐台更新时，先只换 `SECRET_KEY` 与
`ADMIN_PASSWORD`，把 `API_KEY` 排到下次上门维护。

### 事故后的额外动作

1. GitHub 上的旧对象不会因 force-push 立刻消失（`raw.githubusercontent.com/<owner>/<repo>/<旧SHA>/.env` 仍可访问），
   轮换后可向 GitHub Support 提工单请求清理缓存对象；**把仓库转 Private 是最快的止血**。
2. 泄露过的值一律当「已公开」，任何环境都不再复用。
3. 查审计日志有无异常登录：后台「审计日志」页，或 `app.db` 的 `audit_log` 表。

---

## 八、CI 产物化（镜像与安装包）

`.github/workflows/release.yml` 在推 `v*` tag（或手动触发）时产出两件东西，
NAS 上不再 `--build`：

1. **服务端镜像**：`ghcr.io/<owner>/psluyong-lite:<版本>` 与 `:sha-<短SHA>`。
   只推不可变 tag，**不推 `latest`**，避免 NAS 上的版本悄悄漂移。
2. **Windows 安装包**：工件 `windows-installer-<版本>`，NSIS exe。

### 8.1 NAS 使用流水线镜像（推荐）

```bash
# .env
PSLUYONG_IMAGE=ghcr.io/<owner>/psluyong-lite
PSLUYONG_IMAGE_TAG=1.2.0
```

```bash
docker login ghcr.io -u <GitHub用户名>   # 包为私有才需要；密码用 PAT（read:packages）
docker compose pull
docker compose up -d
```

- 镜像是多架构（`linux/amd64` + `linux/arm64`），ARM64 的绿联 NAS 直接 `pull` 即可。
  若 pull 下来的镜像在 NAS 上起不来并报 `exec format error`，多半是流水线漏了
  `platforms:`（`release.yml` 已显式声明，改动前先确认）。
- 首次 `docker login` 的凭据存在 `~/.docker/config.json`，之后 pull 不用再登。
- NAS 不能直连 GHCR 时：在能上网的机器 `docker pull` 后
  `docker save | gzip > psluyong.tar.gz`，拷到 NAS `docker load < psluyong.tar.gz`，
  `PSLUYONG_IMAGE_TAG` 指同一个 tag。
- **NAS 上不要 `docker compose up --build`**：构建要 2G+ 内存和几分钟，还会把
  编译期依赖和失败风险带到生产机；`--build` 只留给开发机。

### 8.2 安装包

仓库 → Actions → `release` 运行 → 页面底部 Artifacts 下载
`windows-installer-<版本>`，解压得到 exe，按「安装包签名与自动更新」的 SOP 分发。

- `tauri.conf.json` 的 `version` 目前手工维护，发版前记得改；工件名以 tag 为准。
- 未签名是已知缺口（见第二节），CI 不假装已签名。
