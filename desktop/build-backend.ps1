# 一条命令打包后端（PyInstaller onedir）
#
# 为什么不是 onefile：onefile 每次启动要把 ~350MB 解到 %TEMP%，首屏慢十秒，
# 而且进程被强杀时会在临时目录留下垃圾。onedir 启动是亚秒级的。
#
# 用法：
#   pwsh -NoProfile -ExecutionPolicy Bypass -File desktop\build-backend.ps1
#   pwsh ... -File desktop\build-backend.ps1 -Python C:\path\to\python.exe
param(
    [string]$Python = "",
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$venvPython = Join-Path $root 'cartoon-print-studio\ai\forge-webui\venv\Scripts\python.exe'

if (-not $Python) {
    if (Test-Path $venvPython) { $Python = $venvPython }
    else { $Python = (Get-Command python -ErrorAction SilentlyContinue).Source }
}
if (-not $Python -or -not (Test-Path $Python)) {
    Write-Error "找不到 Python；用 -Python 指定"
    exit 1
}

Push-Location $here
try {
    Write-Host "使用解释器：$Python"
    & $Python -m PyInstaller --version 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Error "缺少 PyInstaller：$Python -m pip install pyinstaller"
        exit 1
    }

    $args = @('backend.spec', '--noconfirm')
    if ($Clean) { $args += '--clean' }

    & $Python -m PyInstaller @args
    if ($LASTEXITCODE -ne 0) { Write-Error "打包失败"; exit 1 }

    $out = Join-Path $here 'dist\yxz-backend'
    if (-not (Test-Path (Join-Path $out 'yxz-backend.exe'))) {
        Write-Error "没有生成 yxz-backend.exe"
        exit 1
    }

    $size = (Get-ChildItem -Recurse -File $out | Measure-Object Length -Sum).Sum / 1MB
    Write-Host ""
    Write-Host ("完成：{0}" -f $out) -ForegroundColor Green
    Write-Host ("体积：{0:N0} MB" -f $size)

    # 运行期数据文件必须真的在包里：少了它们不会报错，只会在用到时 404
    # （激光卡模板就是这样漏过一次）。
    $required = @(
        '_internal\provider_catalog.json',
        '_internal\assets\laser\activity_stage.png'
    )
    foreach ($relative in $required) {
        $path = Join-Path $out $relative
        if (-not (Test-Path $path)) {
            Write-Error "打包缺少运行期文件：$relative"
            exit 1
        }
    }
    Write-Host "运行期数据文件齐全" -ForegroundColor Green

    # 冒烟：用随机端口起一次，确认 /api/ping 通
    $env:CARTOON_DATA_DIR = Join-Path $env:TEMP 'yxz-build-smoke'
    $env:YXZ_PORT = '0'
    $log = Join-Path $env:TEMP 'yxz-build-smoke.out'
    $proc = Start-Process -FilePath (Join-Path $out 'yxz-backend.exe') -PassThru -WindowStyle Hidden -RedirectStandardOutput $log
    try {
        $port = $null
        for ($i = 0; $i -lt 60 -and -not $port; $i++) {
            Start-Sleep -Milliseconds 500
            $line = Select-String -Path $log -Pattern 'YXZ_BACKEND_PORT=(\d+)' -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($line) { $port = $line.Matches[0].Groups[1].Value }
        }
        if (-not $port) { Write-Warning "60 秒内没读到端口；看日志：$log" }
        else {
            $ping = Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/ping" -UseBasicParsing -TimeoutSec 10
            Write-Host ("冒烟：/api/ping -> {0}" -f $ping.StatusCode) -ForegroundColor Green
        }
    }
    finally {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
}
finally {
    Pop-Location
}
