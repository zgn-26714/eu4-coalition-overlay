[CmdletBinding()]
param(
    [switch]$NoWindow,
    [switch]$Force,
    [switch]$SelfTestUi
)

# EU4 Coalition Overlay - lightweight first-run bootstrapper.
# Downloads a Win64 Python runtime, Pillow, NumPy and Node.js, shows a small
# WinForms progress window, verifies the result and records a completion marker.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }
try { Add-Type -AssemblyName System.Net.Http -ErrorAction Stop } catch { }

$script:Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$script:Runtime = Join-Path $script:Root 'runtime'
$script:PyDir = Join-Path $script:Runtime 'python'
$script:NodeDir = Join-Path $script:Runtime 'node'
$script:CacheDir = Join-Path $script:Runtime '.bootstrap-cache'
$script:Marker = Join-Path $script:Runtime '.bootstrap-complete'
$script:NoWindow = [bool]$NoWindow
$script:SelfTestUi = [bool]$SelfTestUi
$script:BootLogDir = $null
if ($env:EU4_LOG_DIR) {
    $script:BootLogDir = Join-Path $env:EU4_LOG_DIR ''
} elseif ($env:LOCALAPPDATA) {
    $script:BootLogDir = Join-Path $env:LOCALAPPDATA 'EU4CoalitionOverlay\logs'
} else {
    $script:BootLogDir = Join-Path $env:TEMP 'EU4CoalitionOverlay\logs'
}
$script:LogFile = Join-Path $script:BootLogDir 'bootstrap.log'
$script:Cancelled = $false
$script:Busy = $false
$script:Form = $null
$script:StepLabel = $null
$script:DetailLabel = $null
$script:Bar = $null
$script:PercentLabel = $null
$script:CancelButton = $null
$script:UiPumpOk = $false
$script:LastHeadlessKey = ''

# Pinned Win64 dependencies. Python is a portable python-build-standalone
# archive (with Tcl/Tk and pip) unpacked with the built-in tar.exe, so first
# run never invokes an MSI installer, writes the registry or collides with an
# already-installed Python 3.12. Pillow/NumPy match the bundled runtime.
$script:Downloads = @(
    [pscustomobject]@{
        Name = 'Python 3.12.10 便携运行环境'
        File = 'python-3.12.10+20250409-x86_64-pc-windows-msvc-install_only.tar.gz'
        Size = 41960587
        Sha256 = '5ac66ae49a2104efeba985c1dc1cb40987757ee81cc6c7f218d10b801f3276ed'
        Urls = @(
            'https://github.com/astral-sh/python-build-standalone/releases/download/20250409/cpython-3.12.10+20250409-x86_64-pc-windows-msvc-install_only.tar.gz',
            'https://registry.npmmirror.com/-/binary/python-build-standalone/20250409/cpython-3.12.10+20250409-x86_64-pc-windows-msvc-install_only.tar.gz'
        )
    },
    [pscustomobject]@{
        Name = 'Node.js 24.22.3 运行环境'
        File = 'node-v24.22.3-win-x64.zip'
        Size = 37762649
        Sha256 = 'e612af99f626ab415ea225af6bce5c971feb448cb5cae250bb1c3fa50c5f7d9f'
        Urls = @(
            'https://nodejs.org/dist/v24.22.3/node-v24.22.3-win-x64.zip',
            'https://npmmirror.com/mirrors/node/v24.22.3/node-v24.22.3-win-x64.zip'
        )
    },
    [pscustomobject]@{
        Name = 'Pillow 12.3.0 图像库'
        File = 'pillow-12.3.0-cp312-cp312-win_amd64.whl'
        Size = 7227137
        Sha256 = 'a2b55dd6b2a4c4b7d87ffa56bdb33fdc5fdb9a462173861a7bc097f17d91cb09'
        Urls = @(
            'https://files.pythonhosted.org/packages/45/89/da2f7971a317f83d807fdd4065c0af40208e59e692cc43d315a71a0e96d1/pillow-12.3.0-cp312-cp312-win_amd64.whl',
            'https://pypi.tuna.tsinghua.edu.cn/packages/45/89/da2f7971a317f83d807fdd4065c0af40208e59e692cc43d315a71a0e96d1/pillow-12.3.0-cp312-cp312-win_amd64.whl'
        )
    },
    [pscustomobject]@{
        Name = 'NumPy 2.3.5 数值计算库'
        File = 'numpy-2.3.5-cp312-cp312-win_amd64.whl'
        Size = 12782922
        Sha256 = '86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa'
        Urls = @(
            'https://files.pythonhosted.org/packages/2d/57/8aeaf160312f7f489dea47ab61e430b5cb051f59a98ae68b7133ce8fa06a/numpy-2.3.5-cp312-cp312-win_amd64.whl',
            'https://pypi.tuna.tsinghua.edu.cn/packages/2d/57/8aeaf160312f7f489dea47ab61e430b5cb051f59a98ae68b7133ce8fa06a/numpy-2.3.5-cp312-cp312-win_amd64.whl'
        )
    }
)

function Write-BootLog {
    param([string]$Message)
    try {
        if (-not (Test-Path -LiteralPath $script:BootLogDir)) {
            New-Item -ItemType Directory -Path $script:BootLogDir -Force | Out-Null
        }
        $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
        Add-Content -LiteralPath $script:LogFile -Value "[$stamp] [bootstrap] $Message" -Encoding UTF8
    } catch { }
}

function Get-TrimmedText {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return '' }
    $raw = Get-Content -LiteralPath $Path -Raw -ErrorAction SilentlyContinue
    if ($null -eq $raw) { return '' }
    return ([string]$raw).Trim()
}

function Initialize-BootstrapUi {
    if ($script:NoWindow) { return }
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    try { [System.Windows.Forms.Application]::EnableVisualStyles() } catch { }

    $form = New-Object System.Windows.Forms.Form
    $form.Text = 'EU4 包围网观察 · 首次运行准备'
    $form.ClientSize = New-Object System.Drawing.Size(580, 258)
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
    $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.ShowInTaskbar = $true
    $form.TopMost = $true
    $form.BackColor = [System.Drawing.Color]::White
    try {
        $form.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9.5)
    } catch { }

    $heading = New-Object System.Windows.Forms.Label
    $heading.Text = '首次运行需要下载运行环境'
    $heading.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 14, [System.Drawing.FontStyle]::Bold)
    $heading.ForeColor = [System.Drawing.Color]::FromArgb(21, 36, 62)
    $heading.Location = New-Object System.Drawing.Point(24, 18)
    $heading.Size = New-Object System.Drawing.Size(532, 32)
    $form.Controls.Add($heading)

    $sub = New-Object System.Windows.Forms.Label
    $sub.Text = '只需下载一次（约 95 MB），完成后可离线使用。下载期间请保持网络连接。'
    $sub.ForeColor = [System.Drawing.Color]::FromArgb(95, 117, 146)
    $sub.Location = New-Object System.Drawing.Point(26, 54)
    $sub.Size = New-Object System.Drawing.Size(530, 22)
    $form.Controls.Add($sub)

    $stepLabel = New-Object System.Windows.Forms.Label
    $stepLabel.Text = '正在检查运行环境…'
    $stepLabel.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 11, [System.Drawing.FontStyle]::Bold)
    $stepLabel.ForeColor = [System.Drawing.Color]::FromArgb(29, 73, 184)
    $stepLabel.Location = New-Object System.Drawing.Point(26, 88)
    $stepLabel.Size = New-Object System.Drawing.Size(528, 25)
    $form.Controls.Add($stepLabel)

    $detailLabel = New-Object System.Windows.Forms.Label
    $detailLabel.Text = '准备中…'
    $detailLabel.ForeColor = [System.Drawing.Color]::FromArgb(62, 82, 112)
    $detailLabel.Location = New-Object System.Drawing.Point(26, 118)
    $detailLabel.Size = New-Object System.Drawing.Size(528, 30)
    $form.Controls.Add($detailLabel)

    $bar = New-Object System.Windows.Forms.ProgressBar
    $bar.Location = New-Object System.Drawing.Point(26, 158)
    $bar.Size = New-Object System.Drawing.Size(528, 24)
    $bar.Minimum = 0
    $bar.Maximum = 1000
    $bar.Style = [System.Windows.Forms.ProgressBarStyle]::Continuous
    $form.Controls.Add($bar)

    $percentLabel = New-Object System.Windows.Forms.Label
    $percentLabel.Text = ''
    $percentLabel.ForeColor = [System.Drawing.Color]::FromArgb(62, 82, 112)
    $percentLabel.Location = New-Object System.Drawing.Point(26, 188)
    $percentLabel.Size = New-Object System.Drawing.Size(528, 22)
    $form.Controls.Add($percentLabel)

    $cancel = New-Object System.Windows.Forms.Button
    $cancel.Text = '取消'
    $cancel.Location = New-Object System.Drawing.Point(448, 214)
    $cancel.Size = New-Object System.Drawing.Size(106, 30)
    $cancel.FlatStyle = [System.Windows.Forms.FlatStyle]::System
    $cancel.Add_Click({
        $script:Cancelled = $true
        try { $script:CancelButton.Enabled = $false; $script:CancelButton.Text = '正在取消…' } catch { }
        try { $script:DetailLabel.Text = '请在当前步骤结束后再关闭窗口…' } catch { }
    })
    $form.Controls.Add($cancel)

    $hint = New-Object System.Windows.Forms.Label
    $hint.Text = '安装完成后会自动启动悬浮窗；失败时可在日志目录查看 bootstrap.log。'
    $hint.ForeColor = [System.Drawing.Color]::FromArgb(124, 144, 171)
    $hint.Location = New-Object System.Drawing.Point(26, 218)
    $hint.Size = New-Object System.Drawing.Size(412, 22)
    $form.Controls.Add($hint)

    $form.Add_FormClosing({
        param($sender, $eventArgs)
        if ($script:Busy) {
            $script:Cancelled = $true
            $eventArgs.Cancel = $true
        }
    })

    $script:Form = $form
    $script:StepLabel = $stepLabel
    $script:DetailLabel = $detailLabel
    $script:Bar = $bar
    $script:PercentLabel = $percentLabel
    $script:CancelButton = $cancel
    $form.Show()
    $script:UiPumpOk = $true
    Update-BootstrapUi
}

function Update-BootstrapUi {
    if ($script:NoWindow -or $null -eq $script:Form) { return }
    try {
        [System.Windows.Forms.Application]::DoEvents()
    } catch { }
}

function Show-BootstrapProgress {
    param(
        [string]$Step,
        [string]$Detail,
        [double]$Percent = 0,
        [switch]$Marquee
    )
    if ($script:NoWindow) {
        $bucket = if ($Marquee) { 'busy' } else { [int]([math]::Floor($Percent / 10) * 10) }
        $key = "$Step|$Detail|$bucket"
        if ($key -ne $script:LastHeadlessKey) {
            $script:LastHeadlessKey = $key
            $pctText = if ($Marquee) { '' } else { " $bucket%" }
            # Write to the host console directly; pipeline output would be
            # captured together with function return values.
            [Console]::Out.WriteLine("[bootstrap] $Step : $Detail$pctText")
        }
        return
    }
    if ($null -eq $script:Form) { return }
    try {
        $script:StepLabel.Text = $Step
        $script:DetailLabel.Text = $Detail
        if ($Marquee) {
            if ($script:Bar.Style -ne [System.Windows.Forms.ProgressBarStyle]::Marquee) {
                $script:Bar.Style = [System.Windows.Forms.ProgressBarStyle]::Marquee
                $script:Bar.MarqueeAnimationSpeed = 25
            }
            $script:PercentLabel.Text = '正在处理，请稍候…'
        } else {
            if ($script:Bar.Style -ne [System.Windows.Forms.ProgressBarStyle]::Continuous) {
                $script:Bar.Style = [System.Windows.Forms.ProgressBarStyle]::Continuous
            }
            $clamped = [math]::Max(0.0, [math]::Min(100.0, $Percent))
            $script:Bar.Value = [int]([math]::Round($clamped * 10))
            $script:PercentLabel.Text = ('{0:N0}%' -f $clamped)
        }
        Update-BootstrapUi
    } catch { }
}

function Close-BootstrapUi {
    if ($null -ne $script:Form) {
        try {
            $script:Busy = $false
            $script:Form.Close()
            $script:Form.Dispose()
        } catch { }
        $script:Form = $null
    }
}

function Test-FileHashMatches {
    param([string]$Path, [string]$ExpectedSha256, [int64]$ExpectedSize)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    if ($ExpectedSize -gt 0) {
        $len = (Get-Item -LiteralPath $Path).Length
        if ($len -ne $ExpectedSize) { return $false }
    }
    if ($ExpectedSha256) {
        $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $ExpectedSha256.ToLowerInvariant()) { return $false }
    }
    return $true
}

function Download-BootstrapFile {
    param(
        [pscustomobject]$Item,
        [int]$Index,
        [int]$Total
    )
    $destination = Join-Path $script:CacheDir $Item.File
    if (Test-FileHashMatches -Path $destination -ExpectedSha256 $Item.Sha256 -ExpectedSize $Item.Size) {
        Write-BootLog "复用已通过校验的下载文件: $($Item.File)"
        return $destination
    }
    if (Test-Path -LiteralPath $destination) {
        try { Remove-Item -LiteralPath $destination -Force } catch { }
    }
    $part = $destination + '.part'
    $lastError = $null
    for ($i = 0; $i -lt $Item.Urls.Count; $i++) {
        $url = $Item.Urls[$i]
        $part = $destination + '.part'
        try {
            Write-BootLog "开始下载 [$Index/$Total] $($Item.Name): $url"
            Show-BootstrapProgress -Step "$Index/$Total  正在下载 $($Item.Name)" -Detail "正在连接下载服务器…" -Percent 0
            $handler = New-Object System.Net.Http.HttpClientHandler
            $client = New-Object System.Net.Http.HttpClient($handler)
            $client.Timeout = [TimeSpan]::FromMinutes(30)
            try { $client.DefaultRequestHeaders.UserAgent.ParseAdd('EU4CoalitionBootstrap/1.0') } catch { }
            $response = $client.GetAsync($url, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
            if (-not $response.IsSuccessStatusCode) {
                throw "HTTP $([int]$response.StatusCode) $($response.ReasonPhrase)"
            }
            $totalBytes = [int64]$Item.Size
            if ($response.Content.Headers.ContentLength -gt 0) {
                $totalBytes = [int64]$response.Content.Headers.ContentLength
            }
            $stream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
            $file = [System.IO.File]::Open($part, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
            $buffer = New-Object byte[] 131072
            $done = [int64]0
            $watch = [System.Diagnostics.Stopwatch]::StartNew()
            try {
                while (($read = $stream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    if ($script:Cancelled) { throw (New-Object System.OperationCanceledException('用户取消下载')) }
                    $file.Write($buffer, 0, $read)
                    $done += $read
                    if ($watch.ElapsedMilliseconds -ge 80 -or $done -eq $totalBytes) {
                        $watch.Restart()
                        $pct = if ($totalBytes -gt 0) { [math]::Min(100.0, ($done * 100.0 / $totalBytes)) } else { 0.0 }
                        $detail = '{0}  ·  {1:N1} MB / {2:N1} MB' -f $Item.File, ($done / 1MB), ($totalBytes / 1MB)
                        Show-BootstrapProgress -Step "$Index/$Total  正在下载 $($Item.Name)" -Detail $detail -Percent $pct
                    }
                }
            } finally {
                try { $file.Dispose() } catch { }
                try { $stream.Dispose() } catch { }
                try { $response.Dispose() } catch { }
                try { $client.Dispose() } catch { }
            }
            if ($Item.Size -gt 0 -and $done -ne [int64]$Item.Size) {
                throw "下载大小不符：期望 $($Item.Size) 字节，实际 $done 字节"
            }
            Move-Item -LiteralPath $part -Destination $destination -Force
            if (-not (Test-FileHashMatches -Path $destination -ExpectedSha256 $Item.Sha256 -ExpectedSize $Item.Size)) {
                try { Remove-Item -LiteralPath $destination -Force } catch { }
                throw 'SHA-256 校验失败'
            }
            Show-BootstrapProgress -Step "$Index/$Total  已下载 $($Item.Name)" -Detail '下载完成' -Percent 100
            Write-BootLog "下载完成 [$Index/$Total] $($Item.Name): $destination ($done bytes)"
            return $destination
        } catch {
            $message = $_.Exception.Message
            try { Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue } catch { }
            if ($script:Cancelled -or $message -match '取消') {
                throw (New-Object System.OperationCanceledException('用户取消下载'))
            }
            $lastError = $message
            Write-BootLog "下载失败 [$Index/$Total] $url : $message"
            if ($i -lt ($Item.Urls.Count - 1)) {
                Show-BootstrapProgress -Step "$Index/$Total  下载失败，切换备用源" -Detail "$($Item.File) · 正在重试…" -Percent 0
                Start-Sleep -Milliseconds 350
            }
        }
    }
    throw "下载 $($Item.Name) 失败：$lastError"
}

function Wait-BootstrapProcess {
    param(
        [System.Diagnostics.Process]$Process,
        [string]$StepText,
        [string]$Detail
    )
    $script:Busy = $true
    Show-BootstrapProgress -Step $StepText -Detail $Detail -Marquee
    while (-not $Process.HasExited) {
        if ($script:Cancelled) {
            try { $Process.Kill() } catch { }
            throw (New-Object System.OperationCanceledException('用户取消安装'))
        }
        Update-BootstrapUi
        Start-Sleep -Milliseconds 120
    }
    # Parameterless WaitForExit also flushes the exit code for processes
    # started with -PassThru + redirected output in Windows PowerShell 5.1.
    try { $Process.WaitForExit() } catch { }
    return $Process.ExitCode
}

function Expand-BootstrapPython {
    param([string]$ArchivePath)
    $tarExe = Join-Path $env:SystemRoot 'System32\tar.exe'
    if (-not (Test-Path -LiteralPath $tarExe)) {
        throw "系统缺少 tar.exe：$tarExe"
    }
    if (Test-Path -LiteralPath $script:PyDir) {
        try { Remove-Item -LiteralPath $script:PyDir -Recurse -Force } catch {
            throw "无法清理旧的 runtime\python：$($_.Exception.Message)"
        }
    }
    Write-BootLog "解压 Python 3.12.10 便携运行环境到 $($script:Runtime)"
    $script:Busy = $true
    Show-BootstrapProgress -Step '正在解压 Python 3.12.10 便携运行环境' -Detail '解压 Python、Tcl/Tk 与 pip…' -Marquee
    $argsString = '-xzf "{0}" -C "{1}"' -f $ArchivePath, $script:Runtime
    $tarOut = Join-Path $script:CacheDir 'tar-python.log'
    $tarErr = Join-Path $script:CacheDir 'tar-python.err'
    $proc = Start-Process -FilePath $tarExe -ArgumentList $argsString -PassThru -WindowStyle Hidden -Wait -RedirectStandardOutput $tarOut -RedirectStandardError $tarErr
    $code = $proc.ExitCode
    $script:Busy = $false
    Write-BootLog "tar 解压退出码: $code"
    $tarErrorText = ''
    if (Test-Path -LiteralPath $tarErr) { $tarErrorText = (Get-Content -LiteralPath $tarErr -Tail 20 -ErrorAction SilentlyContinue | Out-String).Trim() }
    if ($code -ne 0) { throw "Python 便携包解压失败（退出码 $code）：$tarErrorText" }
    $pythonExe = Join-Path $script:PyDir 'python.exe'
    $pythonwExe = Join-Path $script:PyDir 'pythonw.exe'
    if (-not (Test-Path -LiteralPath $pythonExe) -or -not (Test-Path -LiteralPath $pythonwExe)) {
        throw "Python 解压后未找到 python.exe / pythonw.exe：$($script:PyDir)"
    }
    # Debug symbols are not needed at runtime; dropping them saves ~20 MB.
    try {
        Get-ChildItem -LiteralPath $script:PyDir -Recurse -File -Filter '*.pdb' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
    } catch { }
}

function Expand-BootstrapNode {
    param([string]$ZipPath)
    $prefix = 'node-v24.22.3-win-x64/'
    if (-not (Test-Path -LiteralPath $script:NodeDir)) {
        New-Item -ItemType Directory -Path $script:NodeDir -Force | Out-Null
    }
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $extracted = 0
        foreach ($entry in $zip.Entries) {
            if ($entry.FullName -eq ($prefix + 'node.exe') -or $entry.FullName -eq ($prefix + 'LICENSE')) {
                $dest = Join-Path $script:NodeDir (Split-Path -Leaf $entry.FullName)
                [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $dest, $true)
                $extracted++
            }
        }
        if ($extracted -lt 2) { throw "Node 压缩包内容不完整（仅解出 $extracted 个文件）" }
    } finally {
        $zip.Dispose()
    }
    Write-BootLog "已解压 Node 运行环境到 $($script:NodeDir)"
}

function Install-BootstrapWheels {
    param([string]$PillowWheel, [string]$NumpyWheel)
    $pythonExe = Join-Path $script:PyDir 'python.exe'
    $stdout = Join-Path $script:CacheDir 'pip.stdout.log'
    $stderr = Join-Path $script:CacheDir 'pip.stderr.log'
    $arguments = '-m pip install --no-index --no-deps --disable-pip-version-check --no-warn-script-location --no-cache-dir "{0}" "{1}"' -f $PillowWheel, $NumpyWheel
    Write-BootLog "运行 pip 安装本地 wheels: $PillowWheel ; $NumpyWheel"
    Show-BootstrapProgress -Step '正在安装图像与数值计算依赖（Pillow、NumPy）' -Detail '把下载好的 wheel 安装到随包 Python 环境…' -Marquee
    $proc = Start-Process -FilePath $pythonExe -ArgumentList $arguments -PassThru -WindowStyle Hidden -Wait -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    $code = $proc.ExitCode
    $script:Busy = $false
    try {
        if (Test-Path -LiteralPath $stdout) { Get-Content -LiteralPath $stdout -Tail 40 -ErrorAction SilentlyContinue | ForEach-Object { Write-BootLog "pip: $_" } }
        if (Test-Path -LiteralPath $stderr) { Get-Content -LiteralPath $stderr -Tail 40 -ErrorAction SilentlyContinue | ForEach-Object { Write-BootLog "pip.err: $_" } }
    } catch { }
    Write-BootLog "pip 退出码: $code"
    if ($code -ne 0) { throw "Pillow / NumPy 安装失败（pip 退出码 $code）" }
}

function Test-BootstrapRuntime {
    $pythonExe = Join-Path $script:PyDir 'python.exe'
    $nodeExe = Join-Path $script:NodeDir 'node.exe'
    if (-not (Test-Path -LiteralPath $pythonExe)) { throw '缺少 python.exe' }
    if (-not (Test-Path -LiteralPath $nodeExe)) { throw '缺少 node.exe' }
    $code = 'import tkinter, PIL, numpy; print(tkinter.TkVersion, PIL.__version__, numpy.__version__)'
    $testOut = Join-Path $script:CacheDir 'verify-python.log'
    $testErr = Join-Path $script:CacheDir 'verify-python.err'
    Show-BootstrapProgress -Step '正在校验运行环境' -Detail '验证 Tk、Pillow、NumPy 与 Node.js 可以正常加载…' -Marquee
    $proc = Start-Process -FilePath $pythonExe -ArgumentList ('-B -c "{0}"' -f $code) -PassThru -WindowStyle Hidden -Wait -RedirectStandardOutput $testOut -RedirectStandardError $testErr
    $exit = $proc.ExitCode
    $script:Busy = $false
    $detailOut = Get-TrimmedText -Path $testOut
    $detailErr = Get-TrimmedText -Path $testErr
    Write-BootLog "Python 校验退出码=$exit 输出=$detailOut 错误=$detailErr"
    if ($exit -ne 0) { throw "Python 依赖校验失败：$detailErr" }

    $outFile = Join-Path $script:CacheDir 'verify-node.log'
    $errFile = Join-Path $script:CacheDir 'verify-node.err'
    $nodeProc = Start-Process -FilePath $nodeExe -ArgumentList '--version' -PassThru -WindowStyle Hidden -Wait -RedirectStandardOutput $outFile -RedirectStandardError $errFile
    $nodeExit = $nodeProc.ExitCode
    $script:Busy = $false
    $nodeVersion = Get-TrimmedText -Path $outFile
    Write-BootLog "Node 校验退出码=$nodeExit 版本=$nodeVersion"
    if ($nodeExit -ne 0 -or -not $nodeVersion) { throw 'Node.js 校验失败' }

    # rakaly.exe needs VC runtime DLLs; place the Python-runtime copies next
    # to it so systems without the VC++ redistributable can still decode saves.
    $binDir = Join-Path $script:Root 'eu4coalition\bin'
    if (Test-Path -LiteralPath $binDir) {
        foreach ($name in @('vcruntime140.dll', 'vcruntime140_1.dll')) {
            $source = Join-Path $script:PyDir $name
            $target = Join-Path $binDir $name
            if ((Test-Path -LiteralPath $source) -and -not (Test-Path -LiteralPath $target)) {
                try { Copy-Item -LiteralPath $source -Destination $target -Force } catch { Write-BootLog "复制 $name 失败: $($_.Exception.Message)" }
            }
        }
    }
    return @{ python = $detailOut; node = $nodeVersion }
}

function Complete-Bootstrap {
    $info = [pscustomobject]@{
        completedAt = (Get-Date).ToString('o')
        python = '3.12.10'
        node = '24.22.3'
        pillow = '12.3.0'
        numpy = '2.3.5'
        downloads = @('python-3.12.10+20250409-x86_64-pc-windows-msvc-install_only.tar.gz', 'node-v24.22.3-win-x64.zip', 'pillow-12.3.0-cp312-cp312-win_amd64.whl', 'numpy-2.3.5-cp312-cp312-win_amd64.whl')
    }
    if (-not (Test-Path -LiteralPath $script:Runtime)) { New-Item -ItemType Directory -Path $script:Runtime -Force | Out-Null }
    $info | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $script:Marker -Encoding UTF8
}

$exitCode = 0
$errorMessage = $null
try {
    Initialize-BootstrapUi
    if ($script:SelfTestUi) {
        Show-BootstrapProgress -Step '1/4  正在下载 Python 3.12.10 便携运行环境' -Detail 'python-3.12.10+20250409-x86_64-pc-windows-msvc-install_only.tar.gz  ·  20.0 MB / 40.0 MB' -Percent 50
        for ($i = 0; $i -lt 12; $i++) { Update-BootstrapUi; Start-Sleep -Milliseconds 100 }
        Show-BootstrapProgress -Step '正在安装图像与数值计算依赖（Pillow、NumPy）' -Detail '把下载好的 wheel 安装到随包 Python 环境…' -Marquee
        for ($i = 0; $i -lt 8; $i++) { Update-BootstrapUi; Start-Sleep -Milliseconds 100 }
        Write-BootLog 'UI 自检完成'
        $exitCode = 0
    } elseif (-not $Force -and (Test-Path -LiteralPath $script:Marker) -and (Test-Path -LiteralPath (Join-Path $script:PyDir 'pythonw.exe')) -and (Test-Path -LiteralPath (Join-Path $script:NodeDir 'node.exe'))) {
        Write-BootLog '运行环境已就绪，跳过下载'
        $exitCode = 0
    } else {
        Write-BootLog "首次运行准备开始: root=$($script:Root) log=$($script:LogFile)"
        if (-not (Test-Path -LiteralPath $script:CacheDir)) { New-Item -ItemType Directory -Path $script:CacheDir -Force | Out-Null }
        if (-not (Test-Path -LiteralPath $script:Runtime)) { New-Item -ItemType Directory -Path $script:Runtime -Force | Out-Null }

        $downloaded = @{}
        $index = 0
        foreach ($item in $script:Downloads) {
            $index++
            if ($Force) {
                $candidate = Join-Path $script:CacheDir $item.File
                if (Test-Path -LiteralPath $candidate) { try { Remove-Item -LiteralPath $candidate -Force } catch { } }
            }
            $downloaded[$item.File] = Download-BootstrapFile -Item $item -Index $index -Total $script:Downloads.Count
        }

        Expand-BootstrapPython -ArchivePath $downloaded['python-3.12.10+20250409-x86_64-pc-windows-msvc-install_only.tar.gz']
        Expand-BootstrapNode -ZipPath $downloaded['node-v24.22.3-win-x64.zip']
        Install-BootstrapWheels -PillowWheel $downloaded['pillow-12.3.0-cp312-cp312-win_amd64.whl'] -NumpyWheel $downloaded['numpy-2.3.5-cp312-cp312-win_amd64.whl']
        $verified = Test-BootstrapRuntime
        Complete-Bootstrap
        Write-BootLog "首次运行准备完成: python=$($verified.python) node=$($verified.node)"
        Show-BootstrapProgress -Step '运行环境准备完成' -Detail '正在启动包围网悬浮窗…' -Percent 100
        for ($i = 0; $i -lt 6; $i++) { Update-BootstrapUi; Start-Sleep -Milliseconds 100 }
        try { Remove-Item -LiteralPath $script:CacheDir -Recurse -Force -ErrorAction SilentlyContinue } catch { }
        $exitCode = 0
    }
} catch [System.OperationCanceledException] {
    $errorMessage = '已取消下载。下次双击 start-overlay.cmd 会重新开始。'
    Write-BootLog $errorMessage
    $exitCode = 2
} catch {
    $errorMessage = $_.Exception.Message
    Write-BootLog "失败: $errorMessage"
    Write-BootLog $_.ScriptStackTrace
    $exitCode = 1
} finally {
    Close-BootstrapUi
}

if ($exitCode -ne 0 -and -not $script:NoWindow) {
    try {
        if (-not ('System.Windows.Forms.MessageBox' -as [type])) { Add-Type -AssemblyName System.Windows.Forms }
        [System.Windows.Forms.MessageBox]::Show(
            ("运行环境准备失败：`n`n{0}`n`n详细日志：{1}`n`n请检查网络后重新双击 start-overlay.cmd。" -f $errorMessage, $script:LogFile),
            'EU4 包围网观察 · 首次运行准备',
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Error
        ) | Out-Null
    } catch { }
}
exit $exitCode
