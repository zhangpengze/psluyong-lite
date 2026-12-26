/**
 * check:sidecar 的解释器探针
 *
 * 为什么不直接把 `python ../scripts/verify_sidecar.py` 写进 package.json：
 *   1. 纯 Windows 机器上有 `py` 启动器但 PATH 里没有 `python`；
 *   2. 反过来也有只装了 python.exe、没有 py 启动器的机器；
 *   3. 没激活 venv 时 `python` 可能是 Microsoft Store 的占位符
 *      （它存在、能执行、但只打印一行提示后退出 9009），
 *      直接跑就会以"找不到 python"收场，而真正的问题是 sidecar 没构建——
 *      报错指向错的地方，排查会绕着走一大圈。
 *
 * 所以按"离项目最近优先"的顺序找一个真的能跑的解释器：
 *   仓库 .venv（build_sidecar.ps1 用的就是它，校验和打包必须是同一个）
 *   → py -3（Windows 标准启动器）
 *   → python / python3
 * 一个都跑不通时才明确说"没有 Python"，而不是让脚本文件本身报"找不到"。
 *
 * 找到之后原样转发退出码：verify_sidecar.py 的 1 就是"sidecar 缺失/过小"，
 * 要原封不动交给 npm，不能让包装层把它抹成 0。
 */
import { existsSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const VERIFY = resolve(here, '../../scripts/verify_sidecar.py')

/** [可执行文件, 前置参数, 是否需要先确认文件存在] */
const CANDIDATES = [
  [resolve(here, '../../.venv/Scripts/python.exe'), [], true], // Windows venv
  [resolve(here, '../../.venv/bin/python'), [], true], // POSIX venv
  ['py', ['-3'], false], // Windows 启动器
  ['python', [], false],
  ['python3', [], false],
]

function works(exe, args) {
  if (exe.includes('/') || exe.includes('\\')) {
    if (!existsSync(exe)) return false
  }
  const probe = spawnSync(exe, [...args, '--version'], { stdio: 'ignore' })
  // 占位符 python 会以 9009 退出，status !== 0 足以排除
  return probe.status === 0
}

const picked = CANDIDATES.find(([exe, args]) => works(exe, args))

if (!picked) {
  console.error(
    '[check:sidecar] 找不到可用的 Python 解释器（已尝试仓库 .venv、py -3、python、python3）。\n' +
      '   校验 sidecar 需要 Python；请先按 README 创建 .venv 再重试。',
  )
  process.exit(127)
}

const [exe, args] = picked
const run = spawnSync(exe, [...args, VERIFY], { stdio: 'inherit' })
if (run.error) {
  console.error(`[check:sidecar] 启动 ${exe} 失败：${run.error.message}`)
  process.exit(1)
}
process.exit(run.status === null ? 1 : run.status)
