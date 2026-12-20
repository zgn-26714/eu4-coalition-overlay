[CmdletBinding()]
param(
    [string]$OutputDir = '',
    [switch]$SkipFull,
    [switch]$SkipLight,
    [switch]$KeepStaging
)

# Builds two distributable ZIP archives from the current worktree:
#   full  - application + bundled Python 3.12.14 / Node 24.22.3 / packages
#   light - application only; first run downloads dependencies with progress UI

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$script:Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $OutputDir) { $OutputDir = Join-Path $script:Root 'release' }
$OutputDir = [System.IO.Path]::GetFullPath($OutputDir)
if (-not (Test-Path -LiteralPath $OutputDir)) { New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null }

$version = ''
$initPath = Join-Path $script:Root 'eu4overlay\__init__.py'
if (Test-Path -LiteralPath $initPath) {
    $m = [regex]::Match((Get-Content -LiteralPath $initPath -Raw), '__version__\s*=\s*"([^"]+)"')
    if ($m.Success) { $version = $m.Groups[1].Value }
}
if (-not $version) { $version = 'dev' }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$stagingRoot = Join-Path $env:TEMP ("eu4-release-build-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stagingRoot -Force | Out-Null
$script:StagingRoot = $stagingRoot
$script:OutputDir = $OutputDir
$script:Version = $version

function Copy-ReleaseFile {
    param([string]$RelativePath, [string]$DestRoot)
    $src = Join-Path $script:Root $RelativePath
    if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { throw "缺少发布源文件: $RelativePath" }
    $dst = Join-Path $DestRoot $RelativePath
    $parent = Split-Path -Parent $dst
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Copy-Item -LiteralPath $src -Destination $dst -Force
}

function Copy-ReleaseTree {
    param(
        [string]$RelativeDir,
        [string]$DestRoot,
        [string[]]$ExcludeNames = @(),
        [string[]]$ExcludeExtensions = @()
    )
    $srcDir = Join-Path $script:Root $RelativeDir
    if (-not (Test-Path -LiteralPath $srcDir -PathType Container)) { throw "缺少发布源目录: $RelativeDir" }
    $excludeSet = @{}
    foreach ($name in $ExcludeNames) { $excludeSet[$name.ToLowerInvariant()] = $true }
    $copied = 0
    foreach ($file in (Get-ChildItem -LiteralPath $srcDir -Recurse -File -Force)) {
        $rel = $file.FullName.Substring($srcDir.Length).TrimStart('\', '/')
        $parts = $rel -split '[\\/]'
        $skip = $false
        if ($parts.Length -gt 1) {
            foreach ($part in $parts[0..($parts.Length - 2)]) {
                if ($excludeSet.ContainsKey($part.ToLowerInvariant())) { $skip = $true; break }
            }
        }
        if ($skip) { continue }
        if ($ExcludeExtensions -contains $file.Extension.ToLowerInvariant()) { continue }
        $dst = Join-Path (Join-Path $DestRoot $RelativeDir) $rel
        $parent = Split-Path -Parent $dst
        if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        Copy-Item -LiteralPath $file.FullName -Destination $dst -Force
        $copied++
    }
    return $copied
}

function Copy-CommonRelease {
    param([string]$DestRoot)
    foreach ($name in @('start-overlay.cmd', 'stop-overlay.cmd', 'collect-diagnostics.cmd', 'LICENSE')) {
        Copy-ReleaseFile -RelativePath $name -DestRoot $DestRoot
    }

    $overlayRoot = Join-Path $script:Root 'eu4overlay'
    foreach ($file in (Get-ChildItem -LiteralPath $overlayRoot -File -Filter '*.py')) {
        Copy-ReleaseFile -RelativePath ("eu4overlay\" + $file.Name) -DestRoot $DestRoot
    }
    foreach ($file in (Get-ChildItem -LiteralPath (Join-Path $overlayRoot 'assets\flags') -File)) {
        if ($file.Extension -eq '.png' -or $file.Name -eq 'manifest.json') {
            Copy-ReleaseFile -RelativePath ("eu4overlay\assets\flags\" + $file.Name) -DestRoot $DestRoot
        }
    }
    foreach ($file in (Get-ChildItem -LiteralPath (Join-Path $overlayRoot 'assets') -File -Filter 'guide_page_*.png')) {
        Copy-ReleaseFile -RelativePath ("eu4overlay\assets\" + $file.Name) -DestRoot $DestRoot
    }
    [void](Copy-ReleaseTree -RelativeDir 'eu4overlay\assets\unit_models' -DestRoot $DestRoot)

    foreach ($name in @('service.mjs', 'package.json')) {
        Copy-ReleaseFile -RelativePath ("eu4coalition\" + $name) -DestRoot $DestRoot
    }
    foreach ($file in (Get-ChildItem -LiteralPath (Join-Path $script:Root 'eu4coalition\lib') -File -Filter '*.js')) {
        Copy-ReleaseFile -RelativePath ("eu4coalition\lib\" + $file.Name) -DestRoot $DestRoot
    }
    foreach ($name in @('bridge.py', 'readonly_model.py', 'runtime_probe.py')) {
        Copy-ReleaseFile -RelativePath ("eu4coalition\lib\runtime\" + $name) -DestRoot $DestRoot
    }
    foreach ($file in (Get-ChildItem -LiteralPath (Join-Path $script:Root 'eu4coalition\lib\runtime\psutil') -File)) {
        if ($file.Extension -in @('.py', '.pyd') -or $file.Name -eq 'LICENSE') {
            Copy-ReleaseFile -RelativePath ("eu4coalition\lib\runtime\psutil\" + $file.Name) -DestRoot $DestRoot
        }
    }
    foreach ($file in (Get-ChildItem -LiteralPath (Join-Path $script:Root 'eu4coalition\bin') -File)) {
        if ($file.Name -eq 'rakaly.exe' -or $file.Name -like 'LICENSE*') {
            Copy-ReleaseFile -RelativePath ("eu4coalition\bin\" + $file.Name) -DestRoot $DestRoot
        }
    }
    # The Python runtime ships the VC++ redistributable DLLs; put copies next
    # to rakaly.exe so it can also start on machines without VC++ installed.
    foreach ($name in @('vcruntime140.dll', 'vcruntime140_1.dll')) {
        $src = Join-Path $script:Root ('runtime\python\' + $name)
        if (Test-Path -LiteralPath $src) {
            $dst = Join-Path $DestRoot ('eu4coalition\bin\' + $name)
            Copy-Item -LiteralPath $src -Destination $dst -Force
        }
    }
}

function Write-Utf8BomFile {
    param([string]$Path, [string]$Content)
    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    [System.IO.File]::WriteAllText($Path, $Content, (New-Object System.Text.UTF8Encoding($true)))
}

function Get-UserGuide {
    param([string]$Mode)
    $commonTail = @"


操作：
- 进入 EU4 后按 F8 显示 / 隐藏悬浮窗卡片。
- 按 Ctrl+Alt+Q 退出；需要强制停止时双击 stop-overlay.cmd。
- 卡片右上角“故障诊断”按钮会生成脱敏诊断包并自动打开所在文件夹。
- 日志默认位于 %LOCALAPPDATA%\EU4CoalitionOverlay\logs\。
- 首次读取存档可能需要几秒，请稍候，不要重复点击启动。

注意：
- 请先完整解压到普通文件夹，不要在压缩包预览窗口里直接运行。
- 请保持整个文件夹完整：不要只把 start-overlay.cmd 单独拖到别处运行，也不要删除或单独移动同目录的 runtime、eu4overlay、eu4coalition 等文件夹。
- 仅支持 Windows 10/11 x64；游戏路径、存档路径会自动寻找，一般无需手动配置。
"@
    if ($Mode -eq 'full') {
        $fullGuide = @"
EU4 包围网观察 · 完整运行时版（$($script:Version)）

本版本已内置全部运行环境（Python、Node.js、Pillow、NumPy），解压后无需联网、无需安装任何依赖。

当前为开发版，功能和数值口径可能继续调整，欢迎反馈问题。

启动：
1. 将整个压缩包解压到任意普通文件夹，例如 D:\EU4Coalition 或桌面。
2. 打开解压后的文件夹，双击 start-overlay.cmd。
   - 可能会短暂闪过一个黑色命令窗口，属于正常现象。
   - 程序随后在后台隐藏运行，不弹出主窗口是正常的，不是没有启动。
   - 本版本首次运行无需联网。
   - 如果 Windows SmartScreen 或安全软件提示，请先确认压缩包来源可信，再选择“仍要运行 / 允许访问”。
"@
        return $fullGuide + $commonTail
    }
    $lightGuide = @"
EU4 包围网观察 · 轻量版（$($script:Version)）

本版本体积小，首次启动时会自动联网下载运行环境（约 95 MB 下载量，安装完成后约 230 MB 磁盘占用）：
  - Python 3.12.10 便携运行环境（含 Tcl/Tk 与 pip，不写注册表、不与系统已装 Python 冲突）
  - Node.js 24.22.3
  - Pillow 12.3.0 图像库
  - NumPy 2.3.5 数值计算库

当前为开发版，功能和数值口径可能继续调整，欢迎反馈问题。

首次启动：
1. 将整个压缩包解压到任意普通可写文件夹；不要在压缩包预览窗口里直接运行，也不要只单独复制 start-overlay.cmd。
2. 保持联网，双击 start-overlay.cmd。可能会短暂闪过黑色命令窗口，属于正常现象。
3. 随后会弹出“首次运行准备”进度窗口，依次显示当前正在下载的组件、文件大小和百分比。
4. 下载、安装并校验完成后会自动启动悬浮窗；首次安装通常约 1–3 分钟（取决于网速），之后再次运行不需要联网。
5. 若中途失败或被取消，再次双击 start-overlay.cmd 即可重试（已下载并通过校验的文件会复用，不需要重下已完成的部分）。
6. 若进度窗口长时间不动或失败，请查看日志 %LOCALAPPDATA%\EU4CoalitionOverlay\logs\bootstrap.log；如果安全软件拦截，请先确认压缩包来源可信再允许运行，不要直接关闭杀毒软件。
7. 如需离线使用，请下载完整运行时版；如需重新下载运行环境，可删除 runtime 文件夹后重新双击 start-overlay.cmd。

下载来源：优先 python-build-standalone（GitHub）/ nodejs.org / PyPI，失败时自动切换 npmmirror 与清华 PyPI 镜像。
"@
    return $lightGuide + $commonTail
}

function New-ReleaseZip {
    param([string]$StageDir, [string]$ZipPath, [string]$TopName)
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
    $files = @(Get-ChildItem -LiteralPath $StageDir -Recurse -File -Force | Sort-Object FullName)
    $zip = [System.IO.Compression.ZipFile]::Open($ZipPath, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        $index = 0
        foreach ($file in $files) {
            $rel = $file.FullName.Substring($StageDir.Length).TrimStart('\', '/') -replace '\\', '/'
            [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $zip, $file.FullName, "$TopName/$rel", [System.IO.Compression.CompressionLevel]::Optimal
            ) | Out-Null
            $index++
            if ($index % 1000 -eq 0) { Write-Host ("    packed {0}/{1} files..." -f $index, $files.Count) }
        }
    } finally {
        $zip.Dispose()
    }
    return $files.Count
}

function Build-Release {
    param([ValidateSet('full', 'light')][string]$Mode)
    Write-Host ("== Building {0} release ==" -f $Mode)
    $topName = "EU4-Coalition-Overlay-$($script:Version)-$Mode-win-x64"
    $stage = Join-Path $script:StagingRoot $topName
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    Copy-CommonRelease -DestRoot $stage
    if ($Mode -eq 'full') {
        Write-Host '  copying bundled Python and Node runtime...'
        $runtimeCount = Copy-ReleaseTree -RelativeDir 'runtime\python' -DestRoot $stage -ExcludeNames @('__pycache__') -ExcludeExtensions @('.pyc', '.pyo')
        Copy-ReleaseFile -RelativePath 'runtime\node\node.exe' -DestRoot $stage
        Copy-ReleaseFile -RelativePath 'runtime\node\LICENSE' -DestRoot $stage
        Write-Host ("  copied {0} Python runtime files" -f $runtimeCount)
    } else {
        Copy-ReleaseFile -RelativePath 'packaging\bootstrap.ps1' -DestRoot $stage
        # bootstrap.ps1 is staged at the package root for start-overlay.cmd.
        $nested = Join-Path $stage 'packaging\bootstrap.ps1'
        $rootCopy = Join-Path $stage 'bootstrap.ps1'
        if ((Test-Path -LiteralPath $nested) -and -not (Test-Path -LiteralPath $rootCopy)) {
            Move-Item -LiteralPath $nested -Destination $rootCopy -Force
        }
        if (Test-Path -LiteralPath (Join-Path $stage 'packaging')) {
            Remove-Item -LiteralPath (Join-Path $stage 'packaging') -Force -Recurse
        }
    }

    Write-Utf8BomFile -Path (Join-Path $stage '使用说明.txt') -Content (Get-UserGuide -Mode $Mode)
    $buildInfo = @(
        "Mode: $Mode"
        "Package: $topName"
        "Version: $($script:Version)"
        "BuiltAt: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss K')"
        "Target: Windows 10/11 x64"
        if ($Mode -eq 'full') { 'Runtime: bundled (offline)' } else { 'Runtime: downloaded on first launch (Python 3.12.10, Node 24.22.3, Pillow 12.3.0, NumPy 2.3.5)' }
    )
    Write-Utf8BomFile -Path (Join-Path $stage 'BUILD-INFO.txt') -Content (($buildInfo -join "`r`n") + "`r`n")

    $zipPath = Join-Path $script:OutputDir ($topName + '.zip')
    Write-Host ("  creating {0} ..." -f $zipPath)
    $fileCount = New-ReleaseZip -StageDir $stage -ZipPath $zipPath -TopName $topName
    $item = Get-Item -LiteralPath $zipPath
    $sha = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $summary = [pscustomobject]@{
        Mode = $Mode
        FileName = $item.Name
        FullPath = $item.FullName
        SizeMiB = [math]::Round($item.Length / 1MB, 2)
        Files = $fileCount
        Sha256 = $sha
    }
    Write-Host ("  done: {0} files, {1} MiB, sha256={2}" -f $fileCount, $summary.SizeMiB, $sha)
    return $summary
}

$results = @()
try {
    if (-not $SkipFull) { $results += Build-Release -Mode full }
    if (-not $SkipLight) { $results += Build-Release -Mode light }
    $sums = @()
    foreach ($zipFile in (Get-ChildItem -LiteralPath $script:OutputDir -Filter '*.zip' -File | Sort-Object Name)) {
        $sums += ("{0}  {1}" -f (Get-FileHash -LiteralPath $zipFile.FullName -Algorithm SHA256).Hash.ToLowerInvariant(), $zipFile.Name)
    }
    $sumFile = Join-Path $script:OutputDir 'SHA256SUMS.txt'
    [System.IO.File]::WriteAllText($sumFile, (($sums -join "`r`n") + "`r`n"), [System.Text.Encoding]::ASCII)
    Write-Host ''
    Write-Host '== Build summary =='
    $results | ForEach-Object {
        Write-Host ("{0}: {1} files, {2} MiB" -f $_.FileName, $_.Files, $_.SizeMiB)
        Write-Host ("  sha256 {0}" -f $_.Sha256)
    }
    Write-Host ("Output: {0}" -f $script:OutputDir)
} finally {
    if (-not $KeepStaging) {
        try { Remove-Item -LiteralPath $script:StagingRoot -Force -Recurse -ErrorAction SilentlyContinue } catch { }
    } else {
        Write-Host ("Staging kept at: {0}" -f $script:StagingRoot)
    }
}
