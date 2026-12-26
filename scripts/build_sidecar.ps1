# 打包 Python sidecar 为独立 exe
#
#   powershell -ExecutionPolicy Bypass -File scripts\build_sidecar.ps1
#
# 产物：client\src-tauri\sidecar-dist\psluyong-sidecar.exe
# 说明：用 --onefile 换部署简单，代价是每次启动多 1-2 秒解包。
#
# 为什么要做体积断言：tauri.conf.json 里 resources 写的是 sidecar-dist/**/*，
# 只有占位 README.txt 时它也能匹配成功——安装包照出，员工装上只看到
# "未找到 sidecar"。打包成功不等于 sidecar 可用，这里必须硬拦一次。

# 为什么要显式 exit 1 而不是只靠 throw：
#   $ErrorActionPreference='Stop' 只把 terminating error 变成中止，进程退出码
#   依赖主机实现；被 & 调用、或上层用 -ErrorAction 覆盖时可能拿到 0。
#   打包链路（npm run tauri:build → check:sidecar）必须靠退出码判成败，
#   所以每条失败路径都显式 exit 1。

$ErrorActionPreference = 'Stop'

function Fail([string]$message) {
    # 同时走 Write-Host（人看）和写 stderr + 退出码（机器看）
    Write-Host "[!] $message" -ForegroundColor Red
    [Console]::Error.WriteLine($message)
    exit 1
}

$root = Split-Path -Parent $PSScriptRoot
$outDir = Join-Path $root 'client\src-tauri\sidecar-dist'
$entry = Join-Path $root 'scripts\sidecar_entry.py'

# exe 体积下限（MB）：真实产物 10MB 以上（含 Python 运行时与依赖），
# 几百 KB 说明 PyInstaller 只打了个入口而依赖没进去，或文件被截断。
$minSizeMb = 5

Write-Host "仓库根目录: $root"

# 优先用仓库里的 venv，避免打进去一堆无关包
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    $python = 'python'
    Write-Host "未找到 .venv，使用 PATH 中的 python" -ForegroundColor Yellow
}

Write-Host "检查构建依赖..."
$buildReq = Join-Path $root 'requirements-build.txt'
$runtimeReq = Join-Path $root 'requirements.txt'
$pin = (Select-String -LiteralPath $buildReq -Pattern '^pyinstaller==([^\s#]+)' | Select-Object -First 1).Matches.Groups[1].Value
& $python -c "import importlib.metadata as m, sys; sys.exit(0 if m.version('pyinstaller') == '$pin' else 1)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "未安装固定版本 pyinstaller（$pin），安装运行依赖与构建工具..." -ForegroundColor Yellow
    & $python -m pip install -r $runtimeReq
    if ($LASTEXITCODE -ne 0) { Fail "运行依赖安装失败（exit $LASTEXITCODE）" }
    & $python -m pip install -r $buildReq
    if ($LASTEXITCODE -ne 0) { Fail "pyinstaller 安装失败（exit $LASTEXITCODE）" }
}

if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Path $outDir | Out-Null }
$workDir = Join-Path $root 'build\_sidecar'
if (Test-Path $workDir) { Remove-Item -Recurse -Force $workDir }

Write-Host "开始打包..."
& $python -m PyInstaller `
    --onefile `
    --name psluyong-sidecar `
    --distpath $outDir `
    --workpath $workDir `
    --specpath $workDir `
    --noconfirm `
    --clean `
    --hidden-import win32com.client `
    --hidden-import pythoncom `
    --hidden-import pywintypes `
    --collect-submodules core `
    --collect-submodules client.sidecar `
    --paths $root `
    $entry

if ($LASTEXITCODE -ne 0) { Fail "pyinstaller 打包失败（exit $LASTEXITCODE）" }

$exe = Join-Path $outDir 'psluyong-sidecar.exe'
if (-not (Test-Path $exe)) {
    Fail "未生成 exe（Tauri 会静默打出缺 sidecar 的安装包，已中止）: $exe"
}
$bytes = (Get-Item $exe).Length
if ($bytes -le 0) {
    Fail "exe 是空文件（0 字节），不能用于打包: $exe"
}
$size = [math]::Round($bytes / 1MB, 1)
if ($size -lt $minSizeMb) {
    Fail "exe 仅 $size MB（阈值 ${minSizeMb}MB）：依赖没被收进去或文件被截断，拒绝交付: $exe"
}
Write-Host "完成: $exe ($size MB)" -ForegroundColor Green
