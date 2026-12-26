"""打一个可直接丢到 NAS 上部署的 zip 包。

产物内容（zip 根目录即 NAS 上的项目目录）：
    Dockerfile            构建服务端镜像
    requirements.txt
    server/ bot/ core/    源码
    docker-compose.yml    NAS 专用编排
    .env.example          配置模板（默认包形态：不含任何密钥）
    data/                 运行时数据（可用 --no-data 排除）
    0-操作步骤.txt        包内操作说明

用法：
    .venv\\Scripts\\python.exe scripts\\package_nas.py            # 默认：不含密钥，含数据
    .venv\\Scripts\\python.exe scripts\\package_nas.py --no-data  # 空库部署
    .venv\\Scripts\\python.exe scripts\\package_nas.py --include-env   # 历史行为：带上本机 .env

**默认不把 .env 打进 zip**（与 2026-12 前相反）。理由：
  本机 .env 里有 SECRET_KEY / API_KEY / ADMIN_PASSWORD 的真实值，而 zip 默认落在
  桌面、默认被拖进微信/网盘——一个包丢了就是三个真实密钥。默认安全的形态是
  `.env.example`（占位符），部署机上 `cp .env.example .env` 现填。

`--include-env` 保留给"只在内网受控环境流转"的场景（比如把开发机现成的密钥
一次性带到自己控制的 NAS），但必须过二次确认（`--yes-include-env` 或环境变量
`PSLUYONG_PACKAGE_ALLOW_ENV=1`，两者都没有时交互输入 yes）。确认不是形式主义：
它是把三个真密钥放进一个可被转发的 zip 的最后一道人工闸。
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = Path.home() / "Desktop"

COPY_DIRS = ["server", "bot", "core"]
COPY_FILES = ["requirements.txt", "scripts/rotate_secrets.py", "scripts/preflight_check.py"]
# NAS 上用精简版 Dockerfile（不跑 apt-get，pip 走清华源），避免国内构建卡死
DOCKERFILE_SRC = "deploy/nas/Dockerfile.lean"
SKIP_PARTS = {"__pycache__", ".pytest_cache"}
SKIP_SUFFIX = {".pyc", ".pyo"}

README = """# 期刊数据分析系统（NAS 部署版）

## 一、在 NAS 上跑起来

1. **上传**：UGOS「文件管理」→ docker 共享文件夹 → 新建目录 `psluyong-lite` →
   把本压缩包里的所有内容上传进去并**解压**（保证 `docker-compose.yml` 在该目录第一层）。
2. **建项目**：UGOS「Docker」→「项目」→「创建」→ 项目目录选 `psluyong-lite` →
   编排文件选 `docker-compose.yml` → 创建并启动。
   首次会构建镜像（拉 python:3.11-slim + pip 装依赖），大约 3~8 分钟。
3. **验证**：容器状态为「运行中」后，浏览器打开 `http://NAS的IP:8080/health/ready`，
   返回 ok 即成功。

## 二、日报

启用定时任务后，日报每天按 `DAILY_REPORT_HOUR` / `DAILY_REPORT_MINUTE` 生成并写入数据库，在后台「报表 → 日报」查看和复制摘要。CSV 与 Excel 按所选版本导出，历史统计版本同样保存在数据库内。

报表使用数据库归档，保留后台报表、定时归档及次日终版。独立运维告警仍可配置。

## 三、数据

- 所有数据都在 `data/`（app.db、images、backups），备份它就是备份全部。
- 换机迁移：把 `data/` 整个拷到新机器的项目目录即可。
- 若 `data/` 放在 NFS/SMB 网络共享上，需在 `.env` 加 `SQLITE_JOURNAL_MODE=DELETE`
  （WAL 需要本地文件锁）。

## 四、登录

`.env` 里的 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 与原来一致。
默认 `http://NAS的IP:8080/`，登录后进入「投稿总览」，可在「报表 → 日报」查看当天统计。

## 五、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 日报未自动归档 | 调度任务未启用或执行失败 | 核对 ENABLE_SCHEDULER、业务时区和日志，可在后台手动归档 |
| 员工客户端登录失败 | `API_KEY` 被改过 | `API_KEY` 必须与客户端里填的一致 |
"""


CONFIRM_TOKEN = "含密钥"
ENV_ALLOW_FLAG = "PSLUYONG_PACKAGE_ALLOW_ENV"


def confirm_include_env(non_interactive_ok: bool) -> bool:
    """`--include-env` 的第二道闸：把真密钥放进 zip 之前必须有人点头。

    三条路径任选其一（不要破环 CI/脚本的既有非交互用法）：
      1. `--yes-include-env`（显式意图，适 CI）
      2. 环境变量 PSLUYONG_PACKAGE_ALLOW_ENV=1（适一次性内网流转）
      3. 交互输入“含密钥”三个字（适人工，避免盲敲 y）
    没有 tty 且前两条都不满足 → 直接返回 False，宁可不出包也不静默带密钥。
    """
    if non_interactive_ok:
        return True
    if os.getenv(ENV_ALLOW_FLAG) == "1":
        print(f"  确认来源：环境变量 {ENV_ALLOW_FLAG}=1")
        return True
    if not sys.stdin.isatty():
        print("[!] 非交互环境：--include-env 需要 --yes-include-env 或", file=sys.stderr)
        print(f"    {ENV_ALLOW_FLAG}=1 才能继续", file=sys.stderr)
        return False
    print()
    # 不用 emoji/⚠ 类符号：中文 Windows 控制台是 GBK，写不进去就直接
    # UnicodeEncodeError 把整个打包进程带走——确认闸自己崩了最坑。
    print("[!] 即将把本机 .env（SECRET_KEY / API_KEY / ADMIN_PASSWORD 真实值）打进 zip。")
    print("    这个 zip 一旦外流，三个密钥同时泄露，只能全部轮换。")
    try:
        answer = input(f"   确认请输入“{CONFIRM_TOKEN}”（其它输入取消）：").strip()
    except (EOFError, KeyboardInterrupt):
        # 管道/任务计划器等"isatty 为真但 stdin 已关"的情形：input 会抛 EOFError，
        # 不接住就是带着 traceback 退出（看起来像脚本坏了）。这里当"取消"处理。
        print("\n[!] 读不到输入，已取消", file=sys.stderr)
        return False
    return answer == CONFIRM_TOKEN


def _render_env(path: Path) -> str:
    from io import StringIO

    from dotenv import dotenv_values

    text = path.read_text(encoding="utf-8-sig")
    values = dotenv_values(stream=StringIO(text), interpolate=False)
    if not values.get("PSLUYONG_IMAGE_TAG"):
        if "PSLUYONG_IMAGE_TAG" in values:
            raise ValueError("PSLUYONG_IMAGE_TAG 为空，请填写镜像版本或 local")
        print("本机未设置 PSLUYONG_IMAGE_TAG，部署包补充 local")
        text = text.rstrip("\n") + "\nPSLUYONG_IMAGE_TAG=local\n"
    paths = [key for key in ("DATA_DIR", "IMAGES_DIR", "BACKUP_DIR", "IMAGES_MIRROR_DIR", "DATABASE_URL")
             if values.get(key)]
    if paths:
        print("[!] 请核对容器路径和挂载：" + "、".join(paths) + "。Compose 固定 DATA_DIR=/app/data。")
    return text


def _copy_tree(src: Path, dst: Path) -> int:
    """拷贝目录，跳过缓存与运行时数据。返回文件数。"""
    count = 0
    for item in src.rglob("*"):
        if not item.is_file():
            continue
        if SKIP_PARTS & set(item.parts):
            continue
        if item.suffix in SKIP_SUFFIX:
            continue
        rel = item.relative_to(src)
        if rel.parts and rel.parts[0] == "data":
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        count += 1
    return count


def _copy_data(staging: Path) -> str:
    """用 sqlite 在线备份拷库，保证一致性；再带上图片与日报。"""
    local_data = ROOT / "server" / "data"
    if not local_data.exists():
        return "无本地数据，跳过"

    dst = staging / "data"
    dst.mkdir(parents=True, exist_ok=True)

    src_db = local_data / "app.db"
    if src_db.exists():
        with sqlite3.connect(f"file:{src_db}?mode=ro", uri=True) as s, \
                sqlite3.connect(dst / "app.db") as d:
            s.backup(d)
        size = (dst / "app.db").stat().st_size / 1024 / 1024
        db_note = f"app.db {size:.1f}MB"
    else:
        db_note = "app.db 不存在"

    for sub in ("images", "backups"):
        s = local_data / sub
        if s.is_dir():
            shutil.copytree(s, dst / sub, dirs_exist_ok=True)
    return db_note


def main() -> int:
    ap = argparse.ArgumentParser(
        description="打 NAS 部署 zip（默认不含 .env 密钥）",
        epilog=f"带上本机密钥：--include-env，需要 --yes-include-env 或 {ENV_ALLOW_FLAG}=1 确认",
    )
    ap.add_argument("--no-data", action="store_true", help="不打包 data/，部署空库")
    ap.add_argument("--include-env", action="store_true",
                    help="[敏感] 把本机 .env 打进 zip（默认不打，改放 .env.example）")
    ap.add_argument("--yes-include-env", action="store_true",
                    help="与 --include-env 连用：跳过二次确认（给自动化用）")
    ap.add_argument("--no-env", action="store_true",
                    help="已废弃：现在默认就不打 .env，本参数只为兼容旧脚本，不报错")
    ap.add_argument("--code-only", action="store_true",
                    help="只打包代码与构建文件（不含 .env / data），用于更新已有部署")
    ap.add_argument("--out", type=Path, help="输出 zip 路径（默认桌面）")
    args = ap.parse_args()

    if args.no_env and args.include_env:
        print("[!] --no-env 与 --include-env 相互矛盾", file=sys.stderr)
        return 2
    if args.yes_include_env and not args.include_env:
        print("[!] --yes-include-env 必须与 --include-env 一起用", file=sys.stderr)
        return 2


    # 带密钥前先过闸：宁可不出包，也不静默造一个含真密钥的 zip。
    want_env = args.include_env and not args.code_only
    if want_env and not confirm_include_env(args.yes_include_env):
        print("[!] 已取消：未生成 zip（没有密钥的包 = 默认行为）", file=sys.stderr)
        return 1
    try:
        local_env = _render_env(ROOT / ".env") if want_env else ""
    except (OSError, ValueError) as exc:
        print(f"[!] 无法打包 .env：{exc}", file=sys.stderr)
        return 1

    staging = Path(tempfile.mkdtemp(prefix="pslnas-"))
    try:
        total = 0
        for name in COPY_FILES:
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
            total += 1

        # 精简版 Dockerfile，打包时统一命名为 Dockerfile
        shutil.copy2(ROOT / DOCKERFILE_SRC, staging / "Dockerfile")
        total += 1

        # 构建上下文瘦身：data/ 走 volume，不该进镜像
        shutil.copy2(ROOT / "deploy" / "nas" / ".dockerignore", staging / ".dockerignore")
        total += 1

        # 包内说明书
        shutil.copy2(ROOT / "deploy" / "nas" / "0-操作步骤.txt", staging / "0-操作步骤.txt")
        total += 1

        for name in COPY_DIRS:
            src = ROOT / name
            copied = _copy_tree(src, staging / name)
            if not copied:
                raise FileNotFoundError(f"缺少服务端源码：{src}")
            total += copied

        shutil.copy2(ROOT / "deploy" / "nas" / "docker-compose.yml", staging / "docker-compose.yml")
        # 模板总是带上：默认包里就是它（出厂形态），带 .env 的包里也留一份方便对照。
        shutil.copy2(ROOT / ".env.example", staging / ".env.example")
        total += 2
        if want_env:
            (staging / ".env").write_text(local_env, encoding="utf-8")
            env_note = "已包含 .env（含真实密钥，敏感件，仅限受控内网流转）"
        elif args.code_only:
            env_note = "已排除（--code-only）"
        else:
            env_note = "不含密钥（默认行为；包内为 .env.example，部署机上 cp .env.example .env 现填）"

        data_note = "已排除（空库部署）"
        if not args.no_data and not args.code_only:
            data_note = _copy_data(staging)

        # 按实际打入的文件标记，避免同日不同用途的默认包重名。
        has_data = any(p.is_file() for p in (staging / "data").rglob("*"))
        scope = "仅代码" if args.code_only else ("含数据" if has_data else "无数据")
        if want_env:
            scope += "-含密钥"
        stem = f"psluyong-lite-nas-{date.today():%Y%m%d}-{scope}"
        out = args.out or DESKTOP / f"{stem}.zip"
        out.parent.mkdir(parents=True, exist_ok=True)
        if not args.out:
            number = 1
            while out.exists():
                out = DESKTOP / f"{stem}-{number}.zip"
                number += 1
        # 显式写入目录条目：部分 NAS 的解压工具不会自动创建隐式父目录，
        # 只打包文件条目会导致解压后 server/bot/core 这些文件夹整个消失。
        dir_entries = sorted(
            item.relative_to(staging).as_posix() + "/"
            for item in staging.rglob("*")
            if item.is_dir()
        )
        with zipfile.ZipFile(out, "w" if args.out else "x", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for d in dir_entries:
                z.writestr(zipfile.ZipInfo(d), b"")
            for item in sorted(staging.rglob("*")):
                if item.is_file():
                    z.write(item, item.relative_to(staging).as_posix())
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    size_mb = out.stat().st_size / 1024 / 1024
    print("已生成:", out)
    print(f"  体积      : {size_mb:.1f}MB")
    print(f"  源码文件  : {total} 个")
    print(f"  密钥      : {env_note}")
    print(f"  数据      : {data_note}")
    print()
    if want_env:
        print("[!] 本包含真实密钥：不要传微信群/网盘，不要作为附件发给外部。")
        print("    密钥意外外流时按 docs/DEPLOY.md 第七节轮换（只删提交不够）。")
        print()
    print("下一步：UGOS 文件管理 → 上传这个 zip → 解压到 docker/psluyong-lite/")
    print("        → 按 0-操作步骤.txt 确认 .env、镜像标签和 data/ 写权限，再创建 Docker 项目")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
