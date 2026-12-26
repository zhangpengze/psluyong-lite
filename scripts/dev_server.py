"""开发服务的受控重启器。

只接管本仓库启动的 8080 开发实例，不从“端口有人监听”推断进程身份。
顺序固定为：核对源码身份 -> 停止本仓库旧实例 -> 确认端口释放 -> 启动
当前工作目录 -> 等就绪 -> 核对新进程身份。缺任意一步都拒绝说“已重启”。
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _health(port: int) -> dict | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(
            f"http://127.0.0.1:{port}/health/ready", timeout=5
        ) as response:
            return json.load(response)
    except (OSError, ValueError, urllib.error.URLError, urllib.error.HTTPError):
        return None


def _listener_pid(port: int) -> int | None:
    # Windows 上按端口找 PID 需要 netstat；不把它当进程身份，仅作为错误提示。
    try:
        output = subprocess.check_output(["netstat", "-ano", "-p", "TCP"], text=True, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[1].endswith(f":{port}"):
            return int(parts[4])
    return None


def _port_free(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def _source_identity() -> dict:
    sys.path.insert(0, str(ROOT))
    from server.app import runtime

    return runtime.runtime_info()


def _stop_owned(pid: int, port: int, health: dict | None) -> None:
    """只接受由本启动器登记、且命令行指向当前仓库的进程。"""
    marker = ROOT / ".verify" / f"dev-server-{pid}.json"
    if not marker.exists():
        raise RuntimeError(
            f"端口 {pid} 上的进程没有本启动器登记标记，拒绝结束；"
            "请确认它是否是其他服务后再手动处理。"
        )
    try:
        info = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("开发服务登记标记不可读，拒绝结束进程") from exc
    runtime = (health or {}).get("runtime") or {}
    if (
        info.get("pid") != pid
        or info.get("port") != port
        or Path(str(info.get("root", ""))).resolve() != ROOT.resolve()
        or runtime.get("pid") != pid
    ):
        raise RuntimeError("端口进程与本启动器登记身份不一致，拒绝结束")
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False)
        else:
            raise


def restart(port: int, wait: float) -> int:
    old = _health(port)
    old_pid = _listener_pid(port)
    if old_pid is not None and not _port_free(port):
        _stop_owned(old_pid, port, old)
    deadline = time.monotonic() + wait
    while not _port_free(port) and time.monotonic() < deadline:
        time.sleep(0.2)
    if not _port_free(port):
        raise RuntimeError(f"停止后端口 {port} 仍被占用，拒绝启动")

    env = os.environ.copy()
    log_dir = ROOT / ".verify"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = open(log_dir / "dev-server.log", "w", encoding="utf-8")
    env.update(
        {
            "PSLUYONG_RUN_MODE": "development",
            "PSLUYONG_SOURCE_FINGERPRINT": "",
            "PSLUYONG_STARTED_AT": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "PORT": str(port),
            "PSLUYONG_PID_FILE": str(ROOT / ".verify" / "dev-server.pid"),
        }
    )
    creation = 0
    if os.name == "nt":
        creation = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    child = subprocess.Popen(
        [sys.executable, "-m", "server.run"],
        cwd=ROOT,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        creationflags=creation,
    )
    child_pid_file = ROOT / ".verify" / "dev-server.pid"
    if child_pid_file.exists():
        child_pid_file.unlink()
    last = None
    polls = 0
    while time.monotonic() < deadline:
        health = _health(port)
        current_identity = _source_identity()
        returned = (health or {}).get("runtime") or {}
        actual_pid = (
            child_pid_file.read_text(encoding="ascii").strip()
            if child_pid_file.exists() else None
        )
        polls += 1
        last = {
            "poll": polls,
            "pid_file": actual_pid,
            "health_pid": returned.get("pid"),
            "health_fingerprint": returned.get("fingerprint"),
            "expected_fingerprint": current_identity["fingerprint"],
            "launcher_child_pid": child.pid,
        }
        if (
            actual_pid
            and str(returned.get("pid")) == actual_pid
            and returned.get("fingerprint") == current_identity["fingerprint"]
        ):
            marker = ROOT / ".verify" / f"dev-server-{actual_pid}.json"
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(
                json.dumps({"pid": int(actual_pid), "root": str(ROOT), "port": port}),
                encoding="utf-8",
            )
            print(json.dumps({"pid": int(actual_pid), "runtime": health["runtime"]}, ensure_ascii=False))
            log_file.close()
            return 0
        time.sleep(0.25)
    child.terminate()
    if child_pid_file.exists():
        try:
            os.kill(int(child_pid_file.read_text(encoding="ascii").strip()), signal.SIGTERM)
        except (OSError, ValueError):
            pass
    log_file.flush()
    log_file.close()
    raise RuntimeError(f"新进程未在 {wait:g}s 内通过就绪与源码指纹核对：{last}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--wait", type=float, default=20)
    args = parser.parse_args()
    try:
        return restart(args.port, args.wait)
    except RuntimeError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
