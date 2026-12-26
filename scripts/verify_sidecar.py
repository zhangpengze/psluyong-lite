"""断言 sidecar exe 确实存在且体积合理——在 Tauri 打包之前跑。

为什么需要它：`client/src-tauri/tauri.conf.json` 的 `resources` 写的是
`sidecar-dist/**/*`。这个 glob 只要有占位 `README.txt` 就算匹配成功，于是：

    忘了跑 build_sidecar.ps1 → Tauri 照样出一个完整安装包
    → 员工装完报「未找到 sidecar」（client/src-tauri/src/lib.rs 的启动分支）
    → 现场只能重装，而 CI 那边全绿，没人会怀疑打包链路

打包成功 ≠ sidecar 可用。这道闸把"静默缺件"变成构建期硬失败。

用法（由 client/package.json 的 `check:sidecar` 串在 `tauri:build` 前面）：
    python scripts/verify_sidecar.py
    python scripts/verify_sidecar.py --min-mb 5      # 调体积下限
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "client" / "src-tauri" / "sidecar-dist" / "psluyong-sidecar.exe"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="校验 sidecar exe 存在且体积合理")
    ap.add_argument("--min-mb", type=float, default=5.0,
                    help="体积下限（MB），默认 5；几百 KB 说明依赖没打进去")
    ap.add_argument("--exe", type=Path, default=EXE, help="exe 路径（一般不用改）")
    args = ap.parse_args(argv)

    exe: Path = args.exe
    if not exe.exists():
        print(f"[!] 没找到 {exe}", file=sys.stderr)
        print("    先执行：powershell -ExecutionPolicy Bypass -File scripts/build_sidecar.ps1",
              file=sys.stderr)
        print("    没有它，Tauri 仍会打出安装包（resources 的 glob 只匹配到 README.txt），",
              file=sys.stderr)
        print("    员工端表现为「未找到 sidecar」。已中止打包。", file=sys.stderr)
        return 1

    size_mb = exe.stat().st_size / 1024 / 1024
    if size_mb <= 0:
        print(f"[!] {exe} 是空文件（0 字节），不能打进安装包", file=sys.stderr)
        return 1
    if size_mb < args.min_mb:
        print(f"[!] {exe} 只有 {size_mb:.1f}MB（下限 {args.min_mb}MB）", file=sys.stderr)
        print("    PyInstaller 可能只打了入口、依赖没收集，或产物被截断；重跑 build_sidecar.ps1",
              file=sys.stderr)
        return 1

    print(f"sidecar OK：{exe.name} {size_mb:.1f}MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
