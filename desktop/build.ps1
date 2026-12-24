param(
    [switch]$NoInstall,
    [switch]$NoShortcut,
    [switch]$SkipSelfTest
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$exeName = 'AtomFlow.exe'
Set-Location $here

Write-Host '[1/5] 生成应用图标 ...'
python "$here\make_icon.py" | Out-Host

Write-Host '[2/5] PyInstaller 打包（onedir：EXE + _internal）...'
python -m PyInstaller --noconfirm --clean --distpath "$here\dist" --workpath "$here\build" "$here\AtomFlow.spec" | Out-Host
$built = Join-Path $here "dist\AtomFlow\$exeName"
if (-not (Test-Path $built)) { throw "打包失败：未找到 $built" }

$install = Join-Path $env:LOCALAPPDATA 'Programs\AtomFlow'
if (-not $NoInstall) {
    Write-Host "[3/5] 部署到 $install ..."
    if (Test-Path $install) { Remove-Item -Recurse -Force $install }
    New-Item -ItemType Directory -Path $install -Force | Out-Null
    Copy-Item -Recurse -Force (Join-Path $here 'dist\AtomFlow\*') $install
    $target = Join-Path $install $exeName
    $assistantDir = Join-Path $env:USERPROFILE '.hf_assistant'
    if (-not (Test-Path $assistantDir)) { New-Item -ItemType Directory -Path $assistantDir -Force | Out-Null }
    [IO.File]::WriteAllText((Join-Path $assistantDir 'home.txt'), $root, (New-Object System.Text.UTF8Encoding($false)))
} else {
    $target = $built
}

if (-not $NoShortcut) {
    Write-Host '[4/5] 创建快捷方式（桌面 + 开始菜单）...'
    $ws = New-Object -ComObject WScript.Shell
    $links = @(
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'AtomFlow.lnk'),
        (Join-Path ([Environment]::GetFolderPath('Programs')) 'AtomFlow.lnk')
    )
    foreach ($lnkPath in $links) {
        $lnk = $ws.CreateShortcut($lnkPath)
        $lnk.TargetPath = $target
        $lnk.WorkingDirectory = (Split-Path -Parent $target)
        $lnk.IconLocation = "$target,0"
        $lnk.Description = 'AtomFlow — AtomFlow桌面版（独立窗口 + 系统托盘）'
        $lnk.Save()
        Write-Host "  快捷方式: $lnkPath"
    }
}

if (-not $SkipSelfTest) {
    Write-Host '[5/5] 自检（--self-test：本地服务 + 只读 /api/meta）...'
    $logFile = Join-Path $env:USERPROFILE '.hf_assistant\webui\logs\desktop.log'
    $p = Start-Process -FilePath $target -ArgumentList '--self-test' -PassThru -Wait
    Write-Host "  自检退出码: $($p.ExitCode)（0 = 通过，1 = 失败）"
    if (Test-Path $logFile) {
        Get-Content -Path $logFile -Tail 2 -Encoding UTF8 | ForEach-Object { Write-Host ('  ' + $_) }
    }
}

Write-Host ''
Write-Host '完成：'
Write-Host "  EXE: $target"
Write-Host "  源码打包产物: $built"
