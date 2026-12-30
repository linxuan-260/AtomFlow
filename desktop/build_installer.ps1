param(
    [switch]$SkipPyInstaller
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
Set-Location $here

if (-not $SkipPyInstaller) {
    Write-Host '[1/5] PyInstaller 构建桌面程序 ...'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $here 'build.ps1') -NoInstall -NoShortcut -SkipSelfTest | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "build.ps1 失败 (exit=$LASTEXITCODE)" }
} else {
    Write-Host '[1/5] 跳过 PyInstaller（使用现有 dist\AtomFlow）'
}

$built = Join-Path $here 'dist\AtomFlow'
if (-not (Test-Path (Join-Path $built 'AtomFlow.exe'))) { throw "未找到 PyInstaller 产物：$built\AtomFlow.exe" }
$version = (Get-Content -Raw -Encoding UTF8 (Join-Path $root 'VERSION')).Trim()
if (-not $version) { throw 'VERSION 为空' }
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw "未找到 C# 编译器：$csc" }

$stage = Join-Path $here 'installer\_staging'
$payload = Join-Path $here 'installer\payload.zip'
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
if (Test-Path $payload) { Remove-Item -Force $payload }
New-Item -ItemType Directory -Path $stage -Force | Out-Null

Write-Host '[2/5] 组装独立运行目录（PyInstaller + 配置脚本 + SSH 组件）...'
Copy-Item -Recurse -Force (Join-Path $built '*') $stage
Rename-Item -LiteralPath (Join-Path $stage 'AtomFlow.exe') -NewName 'AtomFlow-Beta5.exe'
foreach ($f in @('hf.ps1', 'hf.cmd', '_hfssh.cs', 'config.example.json', 'VERSION', 'LICENSE', 'THIRD_PARTY_NOTICES.md')) {
    Copy-Item -Force (Join-Path $root $f) (Join-Path $stage $f)
}
# The standalone hf.ps1 also needs the GPU environment helper outside PyInstaller.
$cliPs = Join-Path $stage 'webui/backend/ps'
New-Item -ItemType Directory -Path $cliPs -Force | Out-Null
Copy-Item -Force (Join-Path $root 'webui/backend/ps/gpu_env.sh') $cliPs
Copy-Item -Recurse -Force (Join-Path $root 'licenses') (Join-Path $stage 'licenses')
$sshVendor = Join-Path $here 'vendor\ssh'
if (-not (Test-Path (Join-Path $sshVendor 'Posh-SSH\4.0.0\Assembly\Renci.SshNet.dll'))) { throw "缺少自带 SSH 组件：$sshVendor" }
New-Item -ItemType Directory -Path (Join-Path $stage 'runtime') -Force | Out-Null
Copy-Item -Recurse -Force $sshVendor (Join-Path $stage 'runtime\ssh')

Write-Host '[3/5] 编译卸载程序 ...'
$uninsCs = Join-Path $here 'installer\Uninstall.cs'
$uninsExe = Join-Path $stage 'Uninstall.exe'
& $csc /nologo /target:winexe /optimize+ /win32icon:"$(Join-Path $here 'assets\app.ico')" /out:"$uninsExe" /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll "$uninsCs"
if ($LASTEXITCODE -ne 0) { throw "Uninstall.exe 编译失败 (exit=$LASTEXITCODE)" }

Write-Host '[4/5] 压缩安装载荷 ...'
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($stage, $payload, [System.IO.Compression.CompressionLevel]::Optimal, $false)

Write-Host '[5/5] 编译 Setup.exe ...'
$outDir = Join-Path $here 'dist'
New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$setup = Join-Path $outDir ("AtomFlow-Setup-$version.exe")
$instCs = Join-Path $here 'installer\Installer.cs'
& $csc /nologo /target:winexe /optimize+ /win32icon:"$(Join-Path $here 'assets\app.ico')" /out:"$setup" /resource:"$payload,AtomFlow.Payload.zip" /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll "$instCs"
if ($LASTEXITCODE -ne 0) { throw "Setup.exe 编译失败 (exit=$LASTEXITCODE)" }

Remove-Item -Recurse -Force $stage
Remove-Item -Force $payload
$size = (Get-Item $setup).Length
Write-Host ''
Write-Host "完成：$setup ($([math]::Round($size / 1MB, 2)) MB)"
