"""发布前检查：Git tag 与仓库内所有版本号必须一致。

当前版本分别写在 package.json、Cargo.toml、tauri.conf.json、Cargo.lock、
sidecar/__init__.py、服务端品牌模板里。只要有一个漏改，就会出现“tag 写着
1.2.0，安装包内部还是 1.0.0”的不可追溯发布。

用法：
    python scripts/check_versions.py --tag v1.2.0
    python scripts/check_versions.py              # 只查仓库内部一致
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_FILES = {
    "client/package.json": r'"version"\s*:\s*"([^"]+)"',
    "client/src-tauri/Cargo.toml": r'(?m)^version\s*=\s*"([^"]+)"',
    "client/src-tauri/tauri.conf.json": r'"version"\s*:\s*"([^"]+)"',
    "client/sidecar/__init__.py": r'__version__\s*=\s*"([^"]+)"',
    "server/app/web/templates/brand.html": r"version\s*=\s*'([^']+)'",
}


def find_versions() -> dict[str, str]:
    versions = {}
    for rel, pattern in EXPECTED_FILES.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        match = re.search(pattern, text)
        if not match:
            raise ValueError(f"{rel} 中找不到版本号")
        versions[rel] = match.group(1)
    lock = ROOT / "client/src-tauri/Cargo.lock"
    if lock.exists():
        text = lock.read_text(encoding="utf-8")
        match = re.search(r'\[\[package\]\]\s*\nname\s*=\s*"psluyong-lite"\s*\nversion\s*=\s*"([^"]+)"', text)
        if match:
            versions["client/src-tauri/Cargo.lock"] = match.group(1)
    return versions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查仓库内各版本号是否一致")
    parser.add_argument("--tag", help="发布 tag，例如 v1.2.0；省略时只查内部一致")
    args = parser.parse_args(argv)
    try:
        versions = find_versions()
    except (OSError, ValueError) as exc:
        print(f"[FAIL] {exc}")
        return 1
    values = set(versions.values())
    if len(values) != 1:
        print("[FAIL] 版本号不一致：")
        for path, value in versions.items():
            print(f"  {path}: {value}")
        return 1
    version = next(iter(values))
    if args.tag is not None:
        tag = args.tag.removeprefix("v")
        if tag != version:
            print(f"[FAIL] tag={args.tag} 与仓库版本={version} 不一致")
            return 1
    print(f"[OK] 版本一致：{version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
