# 宜小智工作台 · 交付自检
#
# 用法（在安装目录或任意位置都可以）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File verify-delivery.ps1
#   powershell ... -File verify-delivery.ps1 -InstallDir "D:\YXZ\宜小智工作台"
#
# 它做什么：不启动界面、不花任何钱，直接检查「这台机器能不能用」：
#   1. 安装文件齐不齐（后端 exe / 前端 / 预置模型 / 本地语音模型）
#   2. 安装包里有没有夹带 API key（发布前必须为空）
#   3. 后端能不能起来、端口是不是随机、接口是否正常
#   4. 免费能力：本地语音识别、Edge 语音合成
#   5. 数据目录在哪、能不能写
#
# 退出码：0 = 全绿；1 = 有必须处理的问题。
param(
    [string]$InstallDir = "",
    [int]$TimeoutSec = 90
)

$ErrorActionPreference = 'Stop'
$results = New-Object System.Collections.Generic.List[object]

function Add-Result([string]$Item, [bool]$Ok, [string]$Detail) {
    $results.Add([pscustomobject]@{ 项目 = $Item; 结果 = $(if ($Ok) { 'OK' } else { '失败' }); 说明 = $Detail })
}

function Find-InstallDir {
    $candidates = @()
    if ($InstallDir) { $candidates += $InstallDir }
    $candidates += @(
        (Join-Path $env:LOCALAPPDATA 'Programs\宜小智'),
        (Join-Path $env:LOCALAPPDATA 'Programs\宜小智工作台'),
        (Join-Path $env:LOCALAPPDATA 'Programs\yxz-workstation'),
        (Join-Path $env:ProgramFiles '宜小智工作台'),
        (Join-Path ${env:ProgramFiles(x86)} '宜小智工作台')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path (Join-Path $candidate '宜小智.exe'))) { return $candidate }
    }
    return $null
}

Write-Host "=== 宜小智工作台 · 交付自检 ===" -ForegroundColor Cyan
Write-Host ("时间：{0}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))

$dir = Find-InstallDir
if (-not $dir) {
    Add-Result '安装目录' $false '没找到「宜小智.exe」。用 -InstallDir 指定安装路径'
    $results | Format-Table -AutoSize | Out-String -Width 120 | Write-Host
    exit 1
}
Add-Result '安装目录' $true $dir

# --- 1. 文件齐全 ---
$required = @(
    @{ Path = '宜小智.exe'; Desc = '主程序' },
    @{ Path = 'resources\backend\yxz-backend.exe'; Desc = '后端服务' },
    @{ Path = 'resources\web\index.html'; Desc = '前端页面' },
    @{ Path = 'resources\models\asr\faster-whisper-base\model.bin'; Desc = '快速听写模型' },
    @{ Path = 'resources\models\asr\faster-whisper-small\model.bin'; Desc = '完整听写模型' },
    @{ Path = 'resources\presets\models\pose_wave\model.glb'; Desc = '首页示例模型' }
)
foreach ($item in $required) {
    $full = Join-Path $dir $item.Path
    Add-Result ("文件：" + $item.Desc) (Test-Path $full) $item.Path
}

# --- 2. 包内不能有 key ---
$keyPattern = 'yk-sk-[A-Za-z0-9_-]{16,}|sk-cp-[A-Za-z0-9_\-]{20,}|sk-f[0-9a-f]{20,}|tsk_[A-Za-z0-9_\-]{16,}'
$scanDirs = @((Join-Path $dir 'resources\web'), (Join-Path $dir 'resources\backend'))
$leaks = @()
foreach ($scan in $scanDirs) {
    if (-not (Test-Path $scan)) { continue }
    $leaks += Get-ChildItem -Recurse -File $scan -Include *.js, *.json, *.html, *.txt -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notlike '*.example' } |
        Select-String -Pattern $keyPattern -List -ErrorAction SilentlyContinue
}
$seedFile = Join-Path $dir 'resources\web\provider-seed.json'
if (Test-Path $seedFile) { $leaks += $seedFile }
Add-Result '安装包不含内置 key' ($leaks.Count -eq 0) $(if ($leaks.Count -eq 0) { '扫描通过' } else { ($leaks | ForEach-Object { $_.Path }) -join '; ' })

# --- 3. 后端启动 + 接口 ---
$backend = Join-Path $dir 'resources\backend\yxz-backend.exe'
$dataDir = Join-Path $env:LOCALAPPDATA 'YXZ\data'
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
Add-Result '数据目录可写' (Test-Path $dataDir) $dataDir

$logFile = Join-Path $env:TEMP ("yxz-verify-" + [guid]::NewGuid().ToString('N') + ".log")
$env:YXZ_PORT = '0'
$env:CARTOON_DATA_DIR = $dataDir
# 后端自己不猜前端在哪：正式启动是壳（Electron）告诉它的。这里直接跑 exe，
# 也必须补上，否则 / 与 /setup 都会 404。
$env:CARTOON_FRONTEND_DIR = Join-Path $dir 'resources\web'
$env:YXZ_KEYS_FILE = Join-Path $dataDir 'keys.txt'
$env:YXZ_PRESETS_DIR = Join-Path $dir 'resources\presets'
$env:YXZ_ASR_MODEL_DIR = Join-Path $dir 'resources\models\asr'
$env:YXZ_API_TOKEN = [guid]::NewGuid().ToString('N')
$env:YXZ_ASR_ALLOW_DOWNLOAD = '0'
$env:YXZ_ASR_MODEL = 'small'
$env:YXZ_ASR_FAST_MODEL = 'base'

$process = $null
try {
    $process = Start-Process -FilePath $backend -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $logFile -RedirectStandardError ($logFile + '.err')

    $port = 0
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline -and $port -eq 0) {
        Start-Sleep -Milliseconds 500
        if (Test-Path $logFile) {
            $match = Select-String -Path $logFile -Pattern 'YXZ_BACKEND_PORT=(\d+)' -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($match) { $port = [int]$match.Matches[0].Groups[1].Value }
        }
    }
    Add-Result '后端启动' ($port -gt 0) $(if ($port -gt 0) { "随机端口 $port" } else { "超时未就绪，见 $logFile" })

    if ($port -gt 0) {
        $api = "http://127.0.0.1:$port"
        $checks = @(
            @{ Path = '/api/ping'; Desc = '心跳'; Check = { param($r) $r.StatusCode -eq 200 } },
            @{ Path = '/api/providers/catalog'; Desc = '供应商目录'; Check = { param($r) $r.StatusCode -eq 200 -and ($r.Content -match '"providers"') } },
            @{ Path = '/api/providers/config'; Desc = '预设配置'; Check = { param($r) $r.StatusCode -eq 200 -and ($r.Content -match 'cheapest') } },
                @{ Path = '/api/asr/status'; Desc = '本地语音识别'; Check = { param($r) $r.StatusCode -eq 200 -and ($r.Content -match '"model_present":\s*true') } },
            @{ Path = '/api/tts/edge/voices'; Desc = 'Edge 免费音色'; Check = { param($r) $r.StatusCode -eq 200 -and ($r.Content -match 'zh-CN') } },
            @{ Path = '/setup'; Desc = '配置页可访问'; Check = { param($r) $r.StatusCode -eq 200 -and ($r.Content -match '<!doctype html') } }
        )
        foreach ($check in $checks) {
            try {
                $response = Invoke-WebRequest -Uri ($api + $check.Path) -Headers @{ 'X-YXZ-Token' = $env:YXZ_API_TOKEN } -UseBasicParsing -TimeoutSec 30
                $ok = & $check.Check $response
                Add-Result $check.Desc $ok ("HTTP " + $response.StatusCode)
            }
            catch {
                Add-Result $check.Desc $false $_.Exception.Message
            }
        }
    }
}
finally {
    if ($process -and -not $process.HasExited) { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue }
    Remove-Item $logFile, ($logFile + '.err') -Force -ErrorAction SilentlyContinue
}

Write-Host ""
$results | Format-Table -AutoSize | Out-String -Width 140 | Write-Host

$failed = @($results | Where-Object { $_.结果 -ne 'OK' })
Write-Host ""
if ($failed.Count -eq 0) {
    Write-Host ("全部通过（" + $results.Count + " 项）") -ForegroundColor Green
    Write-Host "双击桌面「宜小智」，在右上角「老师设置」中配置云端服务。" -ForegroundColor Green
    exit 0
}
else {
    Write-Host ("有 " + $failed.Count + " 项失败：") -ForegroundColor Red
    $failed | ForEach-Object { Write-Host ("  - " + $_.项目 + "：" + $_.说明) -ForegroundColor Red }
    exit 1
}
