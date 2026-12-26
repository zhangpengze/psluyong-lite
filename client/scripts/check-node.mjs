import process from 'node:process'

const minimum = [22, 12, 0]
const actual = [process.versions.node].flatMap((value) =>
  value.split('.').slice(0, 3).map((part) => Number.parseInt(part, 10)),
)

function compare(left, right) {
  for (let index = 0; index < right.length; index += 1) {
    const a = left[index] ?? 0
    const b = right[index] ?? 0
    if (a !== b) return a - b
  }
  return 0
}

if (compare(actual, minimum) < 0) {
  console.error(
    `[node-check] 当前 Node.js ${process.versions.node} 不受支持。` +
      '本项目要求 Node.js >= 22.12.0；请升级 Node 后再运行 npm run tauri:dev。',
  )
  process.exit(1)
}
