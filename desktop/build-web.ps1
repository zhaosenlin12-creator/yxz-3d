# 构建前端（发布用）：确保包里不含任何内置 key
#
# 为什么需要这个脚本：`apps/stage-web/.env.local` 里的
# VITE_LOCAL_PROVIDER_BOOTSTRAP_B64 会被 Vite 在构建期内联进 JS。
# 那份 base64 解出来是真实的 MiniMax / DeepSeek key ——
# 只要它参与了一次构建，安装包里就带着 key，任何人 F12 或解包就能拿到。
#
# 开发时仍然照常用 .env.local；这个脚本在构建期间把它移开，构建完再放回去。
#
# 用法：
#   pwsh -NoProfile -ExecutionPolicy Bypass -File desktop\build-web.ps1
param(
    [switch]$KeepLocalEnv
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$web = Join-Path $root 'airi\apps\stage-web'
$envFile = Join-Path $web '.env.local'
$parked = Join-Path $web '.env.local.parked-for-build'

if (-not (Test-Path $web)) {
    Write-Error "找不到前端目录：$web"
    exit 1
}

$moved = $false
if ((Test-Path $envFile) -and -not $KeepLocalEnv) {
    if (Test-Path $parked) { throw "发现上次构建留下的环境备份，请先检查 $parked" }
    Move-Item $envFile $parked
    $moved = $true
    Write-Host "构建期间已移开 .env.local（避免内置 key 进包）" -ForegroundColor Yellow
}

try {
    Push-Location $web
    try {
        & pnpm -F @proj-airi/stage-web build
        if ($LASTEXITCODE -ne 0) { Write-Error "前端构建失败"; exit 1 }
    }
    finally {
        Pop-Location
    }
}
finally {
    if ($moved) {
        Move-Item $parked $envFile
        Write-Host "已恢复 .env.local" -ForegroundColor Yellow
    }
}

# 硬检查：产物里不允许出现 provider bootstrap 的 base64 头，也不允许出现任何真实 key
$dist = Join-Path $web 'dist'

# 第二条泄密路径：public/provider-seed.json 是给「展会那台机器」用的种子文件，
# 里面是明文真实 key；Vite 会把 public/ 原样复制进 dist，于是它跟着安装包走了。
# 发布构建里必须删掉（示例文件保留，说明用途）。
$seed = Join-Path $dist 'provider-seed.json'
if (Test-Path $seed) {
    Remove-Item $seed -Force
    Write-Host "已从构建产物删除 provider-seed.json（含真实 key，不能随包发布）" -ForegroundColor Yellow
}

$leaks = @()
$blob = Get-ChildItem -Recurse -File $dist -Include *.js |
    Select-String -Pattern 'eyJyZXZpc2lvbiI6Inl4ei1ib290c3RyYXA' -List
if ($blob) { $leaks += $blob }

$keys = Get-ChildItem -Recurse -File $dist -Include *.js, *.json, *.html, *.txt |
    Where-Object { $_.Name -notlike '*.example' } |
    Select-String -Pattern 'yk-sk-[A-Za-z0-9_-]{16,}|sk-cp-[A-Za-z0-9_\-]{20,}|sk-f[0-9a-f]{20,}|tsk_[A-Za-z0-9_\-]{16,}' -List
if ($keys) { $leaks += $keys }

if ($leaks.Count -gt 0) {
    Write-Host "!! 构建产物里仍有密钥：" -ForegroundColor Red
    $leaks | ForEach-Object { Write-Host ("   " + $_.Path) }
    exit 1
}

# 去掉 source map：发布版不需要，实测 511 个文件 / 44.6 MB。
$maps = Get-ChildItem -Path $dist -Recurse -File -Filter '*.map' -ErrorAction SilentlyContinue
$mapCount = @($maps).Count
if ($mapCount -gt 0) {
    $mapMB = [math]::Round((($maps | Measure-Object Length -Sum).Sum) / 1MB, 1)
    $maps | Remove-Item -Force
    Write-Host ("已删除 source map：{0} 个 / {1} MB（发布版不需要）" -f $mapCount, $mapMB) -ForegroundColor Yellow
}

$size = (Get-ChildItem -Recurse -File $dist | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("前端构建完成：{0:N0} MB，未内置任何 key" -f $size) -ForegroundColor Green
exit 0
