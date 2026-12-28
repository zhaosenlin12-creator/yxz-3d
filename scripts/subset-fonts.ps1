# 字体子集化（GB2312 + Latin → woff2）
#
# 为什么需要它：两个装饰性中文字体原来各是 21 MB / 30 MB 的完整 TTF，
# 挂在入口 CSS 上，首屏就要拉 51 MB。界面与卡片文字只用得到国标常用字，
# 生僻字浏览器会自动回落到系统中文字体，仍然能显示，只是换了字形。
#
# 什么时候跑：字体文件更新时。产物已经提交在包里，平时不需要跑。
#
# 用法：
#   pwsh -NoProfile -ExecutionPolicy Bypass -File scripts\subset-fonts.ps1
#   pwsh ... -File scripts\subset-fonts.ps1 -Python C:\path\to\python.exe
param(
    [string]$Python = "",
    [string]$Unicodes = "U+0020-007E,U+00A0-00FF,U+2000-206F,U+3000-303F,U+FF00-FFEF"
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$packages = Join-Path $root 'airi\packages'
$tmp = Join-Path $env:TEMP 'yxz-font-subset'

if (-not $Python) {
    $candidate = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
    if (Test-Path $candidate) { $Python = $candidate }
    else { $Python = (Get-Command python -ErrorAction SilentlyContinue).Source }
}
if (-not $Python -or -not (Test-Path $Python)) {
    Write-Error "找不到 Python；用 -Python 指定路径"
    exit 1
}

& $Python -c "import fontTools" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Error "缺少 fonttools：$Python -m pip install fonttools brotli"
    exit 1
}

New-Item -ItemType Directory -Force -Path $tmp | Out-Null

# GB2312 全集（含标点/符号），写成 text-file 供 pyftsubset 使用
$gbFile = Join-Path $tmp 'gb2312.txt'
& $Python -c @"
import io
chars = []
for hi in range(0xA1, 0xF8):
    for lo in range(0xA1, 0xFF):
        try:
            chars.append(bytes([hi, lo]).decode('gb2312'))
        except Exception:
            pass
text = ''.join(sorted(set(chars)))
io.open(r'$gbFile', 'w', encoding='utf-8').write(text)
print('gb2312 chars:', len(text))
"@

$jobs = @(
    @{ Src = "$packages\font-xiaolai\src\files\XiaolaiSC-Regular.ttf"; Out = 'XiaolaiSC-Regular.woff2' },
    @{ Src = "$packages\font-cjkfonts-allseto\src\files\cjkFonts_allseto_v1.11.ttf"; Out = 'cjkFonts_allseto_v1.11.woff2' }
)

foreach ($job in $jobs) {
    if (-not (Test-Path $job.Src)) { Write-Warning "跳过（源文件不存在）：$($job.Src)"; continue }
    $before = (Get-Item $job.Src).Length / 1MB
    $name = Split-Path -Leaf $job.Src
    $pkgDir = Split-Path -Parent (Split-Path -Parent $job.Src)
    foreach ($target in @("$pkgDir\src\files\$($job.Out)", "$pkgDir\dist\files\$($job.Out)")) {
        & $Python -m fontTools.subset $job.Src `
            --output-file=$target `
            --flavor=woff2 `
            --text-file=$gbFile `
            --unicodes=$Unicodes `
            --layout-features='*' --no-hinting --desubroutinize
        $after = (Get-Item $target).Length / 1MB
        Write-Host ("{0,-30} {1,6:N1} MB -> {2,5:N2} MB  {3}" -f $name, $before, $after, $target)
    }
}

Write-Host ""
Write-Host "完成。确认两处 index.css 都指向 .woff2：" -ForegroundColor Cyan
Write-Host "  packages\font-xiaolai\src\index.css  +  dist\index.css"
Write-Host "  packages\font-cjkfonts-allseto\src\index.css  +  dist\index.css"
