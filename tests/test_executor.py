"""worker 子进程与执行管理器测试

全程不依赖 Photoshop：用"模板文件不存在"这条最短的失败路径验证
worker 能把终态落盘；用真实子进程验证 sidecar<->worker 的文件协议。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from client.sidecar.executor import BusyError, Executor
from client.sidecar.worker import read_json, run, write_json_atomic, write_terminal_if_absent

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# worker 用 msvcrt 做 ps.lock 进程锁并调 Photoshop COM，产品只跑 Windows
# （见 client/sidecar/worker.py 的注释）。POSIX 上真子进程会在 worker 里以
# "No module named 'msvcrt'" 失败，这些用例整体跳过；纯文件协议逻辑仍在本文件
# 里跨平台跑（原子写、撕裂写、状态未知等）。
WIN_ONLY = pytest.mark.skipif(
    sys.platform != "win32",
    reason="sidecar worker 依赖 msvcrt/PS COM，仅 Windows 可跑",
)


def _make_params(task_dir: Path, **overrides) -> dict:
    params = {
        "template_path": str(task_dir / "不存在.psd"),  # 最短失败路径，不需要 PS
        "author": "张三",
        "title": "测试标题",
        "output_dir": str(task_dir / "out"),
        "jpg_quality": 10,
        "author_placeholder": "{{作者}}",
        "title_placeholder": "{{标题}}",
        "ps_path": "",
    }
    params.update(overrides)
    return params


def test_atomic_write_is_readable(tmp_path: Path):
    target = tmp_path / "status.json"
    write_json_atomic(target, {"state": "done"})
    assert read_json(target) == {"state": "done"}
    # 原子写不能留临时文件
    assert not list(tmp_path.glob("*.tmp"))


def test_terminal_state_is_written_only_once_under_concurrency(tmp_path: Path):
    target = tmp_path / "status.json"
    payloads = [{"state": "done", "success": True, "index": i} for i in range(12)]

    with ThreadPoolExecutor(max_workers=len(payloads)) as pool:
        written = list(pool.map(lambda payload: write_terminal_if_absent(target, payload), payloads))

    assert written.count(True) == 1
    final = read_json(target)
    assert final in payloads
    assert not list(tmp_path.glob("*.tmp"))


@WIN_ONLY
def test_worker_writes_final_state_without_ps(tmp_path: Path):
    """无 PS 环境：run_export 走到"模板不存在"失败分支，终态必须落盘"""
    write_json_atomic(tmp_path / "params.json", _make_params(tmp_path))
    run(tmp_path)
    status = read_json(tmp_path / "status.json")
    assert status is not None, "worker 必须写终态，哪怕失败"
    assert status["state"] == "done"
    assert status["success"] is False
    assert "模板文件不存在" in status["message"]


def test_worker_missing_params_writes_error(tmp_path: Path):
    run(tmp_path)  # 没有 params.json
    status = read_json(tmp_path / "status.json")
    assert status is not None and status["state"] == "error"


@WIN_ONLY
def test_executor_end_to_end_with_real_subprocess(tmp_path: Path):
    """真实子进程拉起 worker，验证 sidecar<->worker 文件协议全链路"""
    ex = Executor()
    params = _make_params(tmp_path)
    task_id = ex.start(params)

    deadline = time.monotonic() + 30
    status = {}
    while time.monotonic() < deadline:
        status = ex.status(task_id)
        if status.get("finished"):
            break
        assert status["state"] == "running"
        time.sleep(0.3)

    assert status["finished"], f"30 秒内未出终态: {status}"
    assert status["success"] is False
    assert "模板文件不存在" in status["message"]
    # 终态读出后锁必须已释放，可以立刻提交下一个任务
    assert ex.running_task() is None


def test_executor_rejects_concurrent_start(tmp_path: Path):
    ex = Executor()
    # 直接占住锁，模拟上一个任务还在跑
    assert ex._held.acquire(blocking=False)
    with pytest.raises(BusyError):
        ex.start(_make_params(tmp_path))


def test_executor_reports_uncertain_on_crash(tmp_path: Path):
    """worker 退出但没写终态：必须报"结果未知"，绝不能假装成功"""
    ex = Executor()
    task_id = ex.start(_make_params(tmp_path))
    task = ex._tasks[task_id]

    # 模拟"进程退了、终态没写"：杀掉真 worker，删掉它写的 status.json
    task["popen"].kill()
    task["popen"].wait(timeout=10)
    (Path(task["dir"]) / "status.json").unlink(missing_ok=True)

    status = ex.status(task_id)
    assert status["state"] == "uncertain"
    assert status["finished"] is True
    assert status["success"] is False
    assert "结果未知" in status["message"]
    assert ex.running_task() is None
    # 崩溃结论必须持久化；释放任务后再查不能从 uncertain 退化成 unknown。
    assert ex.status(task_id)["state"] == "uncertain"


@WIN_ONLY
def test_status_from_disk_after_release(tmp_path: Path):
    """reaper 先于客户端轮询释放任务后，终态必须仍能从磁盘读回。

    真实 race（50 条批量测试踩到）：worker 退出后，reaper 的 5s 巡查
    先于客户端 1s 轮询释放了任务，之后查询落到 unknown，上层报
    "生成失败"——图已经生出来了、记录却没上报，员工白干一次。
    """
    ex = Executor()
    task_id = ex.start(_make_params(tmp_path))
    task = ex._tasks[task_id]

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if read_json(task["dir"] / "status.json") is not None:
            break
        time.sleep(0.2)
    assert read_json(task["dir"] / "status.json") is not None, "worker 应已写终态"

    # 模拟 reaper 抢在客户端前面释放
    ex._release(task_id)
    assert ex.running_task() is None

    status = ex.status(task_id)
    assert status["finished"] is True
    assert status["success"] is False
    # 必须是 worker 的真实失败原因，而不是假报的"生成失败"
    assert "模板文件不存在" in status["message"]


def test_status_unknown_only_when_no_terminal_file(tmp_path: Path):
    """磁盘上也没有终态文件时，才允许报 unknown"""
    ex = Executor()
    status = ex.status("从不存在的任务id")
    assert status == {"state": "unknown", "finished": True}


@WIN_ONLY
def test_no_lock_leak_under_reaper_poll_race(tmp_path: Path):
    """reaper 与客户端轮询竞速多轮，执行器锁不允许泄漏。

    背景：50 条批量真实测试中偶发一次 409「忙」——用本测试同款压力
    验证证明产品代码获取/释放是平衡的（那次是环境层假象）。守住回归：
    终态已交付给客户端后，下一次 start 必须立刻成功，绝不能报忙。
    """
    ex = Executor()

    def params(i: int) -> dict:
        p = _make_params(tmp_path)
        p["author"] = f"压测{i}"
        return p

    def wait_terminal(task_dir: Path) -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if read_json(task_dir / "status.json") is not None:
                return
            time.sleep(0.05)
        raise AssertionError("30 秒内未出终态")

    for i in range(6):
        task_id = ex.start(params(i))
        wait_terminal(ex._tasks[task_id]["dir"])
        if i % 2 == 0:
            ex._release(task_id)  # reaper 先释放 -> 客户端随后走磁盘回退路径
        status = ex.status(task_id)
        assert status["finished"] is True
        assert "模板文件不存在" in status["message"]

        # 终态交付后必须能立刻启动下一个，不允许 BusyError
        next_id = ex.start(params(i + 100))
        wait_terminal(ex._tasks[next_id]["dir"])
        ex._release(next_id)


def test_status_file_survives_torn_write(tmp_path: Path):
    """params.json 损坏时读回 None，worker 报 error 而不是拿半截参数去跑 PS"""
    bad = tmp_path / "params.json"
    bad.write_text('{"template_path": "截断', encoding="utf-8")
    assert read_json(bad) is None


def test_cancel_writes_cancelled_state_and_kills_worker(tmp_path: Path, monkeypatch):
    """取消必须落成确定的终态，而不是"结果未知"。

    顺序错了（先杀进程再写终态）的话 status() 会先看到进程消失、读不到
    status.json，判成 uncertain，员工被通知"可能已经生成了一张图"，
    然后跑去输出目录翻文件——他只是点了个取消。
    """
    ex = Executor()
    spawned: list[subprocess.Popen] = []

    def never_finishing(self, task_dir):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        spawned.append(proc)
        return proc

    monkeypatch.setattr(Executor, "_spawn_worker", never_finishing)

    task_id = ex.start(_make_params(tmp_path))
    ok, message = ex.cancel(task_id)
    assert ok, message

    # 进程真的被杀掉了
    assert spawned and spawned[0].wait(timeout=10) is not None

    status = ex.status(task_id)
    assert status["state"] == "cancelled"
    assert status["finished"] is True
    assert status["success"] is False
    assert "已取消" in status["message"]
    # 锁必须释放，员工能立刻重试
    assert ex.running_task() is None


def test_cancel_unknown_task_is_soft_failure(tmp_path: Path):
    """取消一个已经结束的任务：返回 False 而不是抛异常"""
    ex = Executor()
    ok, message = ex.cancel("不存在的-task-id")
    assert ok is False
    assert message


def test_cancel_never_overwrites_existing_success(tmp_path: Path):
    class FakePopen:
        killed = False

        def kill(self):
            self.killed = True

    ex = Executor()
    task_dir = tmp_path / "task"
    task_dir.mkdir()
    write_json_atomic(task_dir / "status.json", {"state": "done", "success": True, "image_path": "a.jpg"})
    proc = FakePopen()
    ex._held.acquire()
    ex._tasks["task"] = {"popen": proc, "dir": task_dir, "started": time.monotonic()}
    ex._current_task_id = "task"

    ok, message = ex.cancel("task")

    assert ok is True
    assert "已经结束" in message
    assert proc.killed is False
    assert read_json(task_dir / "status.json")["state"] == "done"
    assert ex.running_task() is None


def test_timeout_never_overwrites_existing_success(tmp_path: Path):
    class FakePopen:
        killed = False

        def kill(self):
            self.killed = True

    ex = Executor()
    task_dir = tmp_path / "task"
    task_dir.mkdir()
    write_json_atomic(task_dir / "status.json", {"state": "done", "success": True, "image_path": "a.jpg"})
    proc = FakePopen()
    ex._held.acquire()
    task = {"popen": proc, "dir": task_dir, "started": time.monotonic() - 999}
    ex._tasks["task"] = task
    ex._current_task_id = "task"

    status = ex._abort_timeout("task", task)

    assert status["state"] == "done"
    assert status["success"] is True
    assert proc.killed is False
    assert read_json(task_dir / "status.json")["state"] == "done"
    assert ex.running_task() is None


def test_cancel_then_start_again(tmp_path: Path):
    """取消之后必须能立刻再开一个任务，否则员工就卡死了"""
    ex = Executor()

    import client.sidecar.executor as executor_mod

    real_spawn = executor_mod.Executor._spawn_worker

    def slow_then_real(self, task_dir):
        return subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    executor_mod.Executor._spawn_worker = slow_then_real
    try:
        task_id = ex.start(_make_params(tmp_path))
        assert ex.cancel(task_id)[0] is True
        assert ex.running_task() is None
    finally:
        executor_mod.Executor._spawn_worker = real_spawn

    # 取消后重新提交：这次走真 worker（模板不存在 → 失败终态），
    # 只要没抛 BusyError 就说明锁已经放干净了
    second = ex.start(_make_params(tmp_path))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if ex.status(second).get("finished"):
            return
        time.sleep(0.2)
    raise AssertionError("取消后重新提交的任务没有出终态")


# ========== 硬超时看门狗（item 16）==========
# 旧行为：只要 worker 进程还活着，status() 就永远返回 running。PS 卡在模态框上
# 时那个进程永远活着 —— busy 锁永不释放，之后每一次生成都撞 409「上一次还没
# 结束」。心跳在这里帮不上忙：worker 卡在 COM 调用里时 pywin32 会释放 GIL，
# 心跳线程照常每 2 秒 touch，看起来一切正常。


def test_should_abort_只看总耗时():
    from client.sidecar.executor import HARD_TIMEOUT_S, should_abort

    assert should_abort(0) is False
    assert should_abort(HARD_TIMEOUT_S - 1) is False
    assert should_abort(HARD_TIMEOUT_S) is True
    assert should_abort(HARD_TIMEOUT_S + 60) is True
    # 阈值可传：测试和将来调参都不用改全局
    assert should_abort(10, limit_s=10) is True
    assert should_abort(9.9, limit_s=10) is False


def test_timeout_final_绝不报成功():
    """图有可能已经导出来了，只是 PS 卡在收尾——所以只能判"结果未知"，
    并且文案必须让员工自己去成品保存目录看一眼"""
    from client.sidecar.executor import timeout_final

    final = timeout_final(300_000)

    assert final["state"] == "timeout"
    assert final["success"] is False
    assert final["image_path"] == ""
    assert "成品保存目录" in final["message"]
    assert final["duration_ms"] == 300_000
    assert any("暂存盘" in w for w in final["warnings"]), "要提醒文档越叠越多这件事"


def _stuck_task(ex: Executor, tmp_path: Path) -> tuple[str, subprocess.Popen]:
    """拉一个永不结束的 worker，然后把开始时间往前拨到超时线外"""
    spawned: list[subprocess.Popen] = []
    ex._spawn_worker = lambda task_dir: _sleeper(spawned)  # type: ignore[method-assign]
    task_id = ex.start(_make_params(tmp_path))
    return task_id, spawned[0]


def _sleeper(spawned: list) -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    spawned.append(proc)
    return proc


def test_status_aborts_when_hard_timeout(tmp_path: Path):
    """轮询路径：超时就中止、落终态、杀 worker、放锁"""
    import client.sidecar.executor as executor_mod

    ex = Executor()
    task_id, proc = _stuck_task(ex, tmp_path)
    task_dir: Path = ex._tasks[task_id]["dir"]
    try:
        ex._tasks[task_id]["started"] = time.monotonic() - executor_mod.HARD_TIMEOUT_S - 1

        status = ex.status(task_id)

        assert status["finished"] is True
        assert status["state"] == "timeout"
        assert status["success"] is False
        assert "成品保存目录" in status["message"]
        assert proc.wait(timeout=10) is not None, "worker 必须真的被杀掉"
        assert ex.running_task() is None, "锁必须放掉，否则下一次生成永远 409"
        # 终态要落盘：客户端可能已经关了，下次启动要能读出同一份结论
        assert read_json(task_dir / "status.json")["state"] == "timeout"
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_sweep_aborts_hard_timeout_without_any_polling(tmp_path: Path):
    """没人轮询时也要中止：员工关了窗口、前端死了，busy 不能永远挂着"""
    import client.sidecar.executor as executor_mod

    ex = Executor()
    task_id, proc = _stuck_task(ex, tmp_path)
    try:
        task = ex._tasks[task_id]
        task["started"] = time.monotonic() - executor_mod.HARD_TIMEOUT_S - 1

        ex._sweep_once()  # 就是 reaper 每 5 秒做的那件事

        assert proc.wait(timeout=10) is not None
        assert ex.running_task() is None
        assert read_json(task["dir"] / "status.json")["state"] == "timeout"
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_sweep_releases_lock_when_worker_crashes_without_final_state(tmp_path: Path):
    """worker 崩溃、没写终态、也没人轮询：busy 锁必须放掉。

    原来 reaper 只在 status.json 存在时放锁——PS 访问违例带走 worker 后，
    员工关了窗口就再也没人轮询，busy 永远挂着，之后每次生成都撞 409
    「上一次生成还没结束」，只能重启软件。
    """
    ex = Executor()
    task_id, proc = _stuck_task(ex, tmp_path)
    task_dir: Path = ex._tasks[task_id]["dir"]
    try:
        proc.kill()  # 模拟硬崩溃：进程没了，status.json 也没写
        proc.wait(timeout=10)
        assert ex.running_task() == task_id, "没人轮询时锁确实还占着"

        ex._sweep_once()

        assert ex.running_task() is None, "崩溃的任务必须放锁"
        final = read_json(task_dir / "status.json")
        assert final["state"] == "uncertain" and final["success"] is False
        # 放锁之后再来查，读到的必须是"结果未知"——unknown 会被上层当失败入库
        assert ex.status(task_id)["state"] == "uncertain"

        # 可以立刻开始下一次生成，不用重启软件
        assert ex.start(_make_params(tmp_path)) != task_id
    finally:
        proc.kill()
        proc.wait(timeout=10)
        for task in ex._tasks.values():
            task["popen"].kill()
            task["popen"].wait(timeout=10)


def test_sweep_leaves_fresh_task_alone(tmp_path: Path):
    """刚开始跑的任务不能被巡查误杀"""
    ex = Executor()
    task_id, proc = _stuck_task(ex, tmp_path)
    try:
        ex._sweep_once()

        assert proc.poll() is None, "3 秒的任务不该被当成超时"
        assert ex.running_task() == task_id
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_late_release_does_not_unlock_the_next_task(tmp_path: Path):
    """旧任务的迟到收尾不能放掉新任务正持有的锁。

    真实路径：任务 A 出终态 -> 轮询放锁 -> 员工立刻点第二次生成（任务 B
    正在驱动 PS）-> reaper 这一拍又对 A 走一次收尾。无条件 release 时放掉
    的是 B 的锁，第三次点击就能启动 C，两个 worker 同时驱动 Photoshop 的
    COM，成品互相串改。
    """
    ex = Executor()
    first, first_proc = _stuck_task(ex, tmp_path)
    second_proc = None
    try:
        write_json_atomic(ex._tasks[first]["dir"] / "status.json", {"state": "done", "success": True})
        assert ex.status(first)["finished"] is True

        second, second_proc = _stuck_task(ex, tmp_path)
        assert ex.running_task() == second

        ex._release(first)  # reaper / 迟到的取消对旧任务再收一次尾

        assert ex.running_task() == second, "新任务仍在跑，状态不能被旧任务清掉"
        with pytest.raises(BusyError):
            ex.start(_make_params(tmp_path))
        assert second_proc.poll() is None
    finally:
        first_proc.kill()
        first_proc.wait(timeout=10)
        if second_proc is not None:
            second_proc.kill()
            second_proc.wait(timeout=10)


def test_worker_is_told_to_watch_the_sidecar_not_tauri(tmp_path: Path, monkeypatch):
    """env 从 Tauri 继承下来那个 pid 是**爷爷**的，必须覆盖成 sidecar 自己的：
    worker 要盯的是"我爹还在不在"，爷爷死没死跟它没关系（爹会给它收尸）"""
    import client.sidecar.executor as executor_mod

    seen: dict = {}

    class FakePopen:
        pid = 4242

        def poll(self):
            return None

        def kill(self):
            pass

    def fake_popen(cmd, **kwargs):
        seen["env"] = dict(kwargs.get("env") or {})
        return FakePopen()

    monkeypatch.setenv("PSLUYONG_PARENT_PID", "999999")  # 假装是 Tauri 传下来的
    monkeypatch.setattr(executor_mod.subprocess, "Popen", fake_popen)

    ex = Executor()
    ex.start(_make_params(tmp_path))

    assert seen["env"]["PSLUYONG_PARENT_PID"] == str(os.getpid())


def test_status_treats_illegal_task_id_as_unknown():
    """轮询一个非法 id 不能去拼路径，也不能崩：就当没有这个任务"""
    ex = Executor()

    status = ex.status("../../Windows/win.ini")

    assert status == {"state": "unknown", "finished": True}


def test_status_never_reads_outside_the_executions_dir(tmp_path, monkeypatch):
    """把"能读到执行目录之外"做成可观测的：外面放一份看起来正常的终态

    朴素拼路径的写法会落到 `executions/../secret/status.json`，于是返回
    done/success——也就是"请求里的字符串决定读哪个文件"。这里要求它读不到。
    """
    import client.sidecar.config as config_mod

    secret_dir = tmp_path / "secret"
    secret_dir.mkdir()
    (secret_dir / "status.json").write_text(
        json.dumps({"state": "done", "success": True, "image_path": "x.jpg"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(config_mod, "app_data_dir", lambda: tmp_path)

    status = Executor().status("../secret")

    assert status == {"state": "unknown", "finished": True}
