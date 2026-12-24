#requires -Version 5.1
<#
  hf.ps1 — AtomFlow（Windows PowerShell 5.1 + SSH.NET）
  主机密钥校验：SSH 与 SCP 在发送密码前先校验主机指纹；
    首次 login 由用户核对指纹后才保存；之后不一致/无法校验一律拒绝。
  凭据：DPAPI（Export-Clixml）存 %USERPROFILE%\.hf_assistant\cred.xml；
    指纹存同目录 hostfingerprint.txt（logout 默认不清除）。
#>
param(
    [Parameter(Position = 0)][string]$Command = '',
    [Parameter(Position = 1)][string]$Name = '',
    [switch]$Offline,
    [switch]$Smoke,
    [switch]$PurgeHostKey,
    [Parameter(Position = 2)][string]$Node = '',
    [switch]$LocalOnly
)

$ErrorActionPreference = 'Continue'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ConfigPath = Join-Path $ScriptDir 'config.json'
if ($env:HF_ACTIVE_CONFIG -and (Test-Path $env:HF_ACTIVE_CONFIG)) { $ConfigPath = $env:HF_ACTIVE_CONFIG }
if (-not (Test-Path $ConfigPath)) { Write-Host '缺少 config.json'; exit 1 }
$Cfg = Get-Content -Raw -Encoding UTF8 $ConfigPath | ConvertFrom-Json
$Srv = $Cfg.server

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
try { [Console]::OutputEncoding = $Utf8NoBom } catch {}
$OutputEncoding = $Utf8NoBom

$LogDir = Join-Path $ScriptDir 'logs'
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
$LogFile = Join-Path $LogDir ('hf_' + (Get-Date -Format 'yyyyMMdd') + '.log')

$CredDir = Join-Path $env:USERPROFILE '.hf_assistant'
if ($env:HF_ACTIVE_CRED_DIR) { $CredDir = $env:HF_ACTIVE_CRED_DIR }
$CredFile = Join-Path $CredDir 'cred.xml'
$FpFile = Join-Path $CredDir 'hostfingerprint.txt'
$JumpCredFile = Join-Path $CredDir 'jump_cred.xml'
$JumpFpFile = Join-Path $CredDir 'jump_fingerprint.txt'
$JumpEnabled = [bool]$Srv.jumpEnabled
$JumpHost = [string]$Srv.jumpHost
$JumpPort = if ($Srv.jumpPort) { [int]$Srv.jumpPort } else { 22 }
$JumpUser = [string]$Srv.jumpUser
if (-not (Test-Path $CredDir)) { New-Item -ItemType Directory -Path $CredDir -Force | Out-Null }

# ---------- C# 辅助类（Renci.SshNet + 同步主机指纹校验） ----------
$m = Get-Module -ListAvailable Posh-SSH | Select-Object -First 1
$sshnetDll = if ($m) { Join-Path $m.ModuleBase 'Assembly\Renci.SshNet.dll' } else { '' }
$netstd = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\netstandard.dll'
try { [void][Reflection.Assembly]::LoadFrom($sshnetDll) } catch { }
$ad = Split-Path $sshnetDll
foreach ($d in @('BouncyCastle.Cryptography.dll','System.Memory.dll','System.Buffers.dll','System.Runtime.CompilerServices.Unsafe.dll','System.Numerics.Vectors.dll','Microsoft.Bcl.AsyncInterfaces.dll','System.Threading.Tasks.Extensions.dll','System.Formats.Asn1.dll')) { $p2 = Join-Path $ad $d; if (Test-Path $p2) { try { [void][Reflection.Assembly]::LoadFrom($p2) } catch { } } }
$csFile = Join-Path $ScriptDir '_hfssh.cs'
if (-not ('HfSsh' -as [type])) {
    Add-Type -Path $csFile -ReferencedAssemblies @($sshnetDll, $netstd)
}

function Write-Log([string]$msg) {
    Write-Host ('[' + (Get-Date -Format 'HH:mm:ss') + '] ' + $msg)
    try { Add-Content -Path $LogFile -Value ('[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $msg) -Encoding UTF8 } catch {}
}
function Get-SavedCredential {
    if (-not (Test-Path $CredFile)) { return $null }
    try { return (Import-Clixml -Path $CredFile) } catch { Write-Log '读取凭据失败（请重新 login）'; return $null }
}
function Get-PasswordString($cred) {
    $b = $cred.Password.Copy()
    return [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($b))
}
function Get-TrustedFp {
    if (Test-Path $FpFile) { return (Get-Content $FpFile -Raw).Trim() }
    return $null
}
function Decode-EnvB64([string]$s) {
    if (-not $s) { return '' }
    try { return [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($s)) } catch { return '' }
}
function Get-AuthPassword {
    if ($env:HF_LOGIN_PWD_B64) {
        $p = Decode-EnvB64 $env:HF_LOGIN_PWD_B64
        if ($p) { return $p }
    }
    $cred = Get-SavedCredential
    if ($cred) {
        if ([string]$cred.UserName -and ([string]$cred.UserName -ne [string]$Srv.user)) { throw '已保存凭据用户名与当前用户名不一致' }
        return (Get-PasswordString $cred)
    }
    return $null
}
function Get-JumpPassword {
    if ($env:HF_JUMP_PWD_B64) {
        $p = Decode-EnvB64 $env:HF_JUMP_PWD_B64
        if ($p) { return $p }
    }
    if (Test-Path $JumpCredFile) {
        try { return (Get-PasswordString (Import-Clixml -Path $JumpCredFile)) } catch { return $null }
    }
    return $null
}
function Invoke-HfSSH([string]$bashScript) {
    $pwd = $null
    try { $pwd = Get-AuthPassword } catch { return @{ Code = 255; Out = $_.Exception.Message } }
    if (-not $pwd) { return @{ Code = 255; Out = '未登录：请先连接服务器' } }
    $fp = Get-TrustedFp
    if (-not $fp) { return @{ Code = 255; Out = '未信任主机指纹：请先连接服务器并由你核对指纹' } }
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($bashScript -replace "`r`n", "`n")))
    if ($JumpEnabled) {
        if (-not (Test-Path $JumpFpFile)) { return @{ Code = 255; Out = '未信任跳板机主机指纹：请先连接服务器并由你核对指纹' } }
        $jfp = (Get-Content $JumpFpFile -Raw).Trim()
        $jpwd = Get-JumpPassword
        if (-not $jpwd) { return @{ Code = 255; Out = '缺少跳板机密码' } }
        $raw = [HfSsh]::RunJump([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $pwd, $fp, $JumpHost, $JumpPort, $JumpUser, $jpwd, $jfp, ('echo ' + $b64 + ' | base64 -d | bash -s'))
    } else {
        $raw = [HfSsh]::Run([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $pwd, $fp, ('echo ' + $b64 + ' | base64 -d | bash -s'))
    }
    if ($raw.StartsWith('JUMP_HOSTKEY_MISMATCH')) { return @{ Code = 255; Out = ('JUMP_HOSTKEY_MISMATCH ' + $raw) } }
    if ($raw.StartsWith('HOSTKEY_MISMATCH')) { return @{ Code = 255; Out = ('HOSTKEY_MISMATCH ' + $raw) } }
    if ($raw.StartsWith('HOSTKEY_OR_CONN_ERR')) { return @{ Code = 255; Out = $raw } }
    $parts = $raw.Split('|', 3)
    return @{ Code = [int]$parts[1]; Out = $parts[2] }
}
function Send-FileToServer([string]$local, [string]$remote) {
    $pwd = $null
    try { $pwd = Get-AuthPassword } catch { Write-Log ('上传失败：' + $_.Exception.Message); return $false }
    $fp = Get-TrustedFp
    if (-not $pwd -or -not $fp) { Write-Log '未登录或未信任主机指纹'; return $false }
    if ($JumpEnabled) {
        if (-not (Test-Path $JumpFpFile)) { Write-Log '未信任跳板机主机指纹'; return $false }
        $jfp = (Get-Content $JumpFpFile -Raw).Trim(); $jpwd = Get-JumpPassword
        if (-not $jpwd) { Write-Log '缺少跳板机密码'; return $false }
        $ok = [HfSsh]::UploadJump([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $pwd, $fp, $JumpHost, $JumpPort, $JumpUser, $jpwd, $jfp, $local, $remote)
    } else {
        $ok = [HfSsh]::Upload([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $pwd, $fp, $local, $remote)
    }
    if (-not $ok) { Write-Log '上传失败（主机指纹不匹配或连接失败）' }
    return $ok
}
function Get-FileFromServer([string]$remote, [string]$local) {
    $pwd = $null
    try { $pwd = Get-AuthPassword } catch { Write-Log ('下载失败：' + $_.Exception.Message); return $false }
    $fp = Get-TrustedFp
    if (-not $pwd -or -not $fp) { Write-Log '未登录或未信任主机指纹'; return $false }
    if ($JumpEnabled) {
        if (-not (Test-Path $JumpFpFile)) { Write-Log '未信任跳板机主机指纹'; return $false }
        $jfp = (Get-Content $JumpFpFile -Raw).Trim(); $jpwd = Get-JumpPassword
        if (-not $jpwd) { Write-Log '缺少跳板机密码'; return $false }
        $ok = [HfSsh]::DownloadJump([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $pwd, $fp, $JumpHost, $JumpPort, $JumpUser, $jpwd, $jfp, $remote, $local)
    } else {
        $ok = [HfSsh]::Download([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $pwd, $fp, $remote, $local)
    }
    if (-not $ok) { Write-Log '下载失败（主机指纹不匹配或连接失败）' }
    return $ok
}
function Save-Credential($cred) {
    if (-not (Test-Path $CredDir)) { New-Item -ItemType Directory -Path $CredDir | Out-Null }
    & icacls $CredDir /inheritance:r /grant:r ($env:USERNAME + ':(OI)(CI)F') 2>$null | Out-Null
    $cred | Export-Clixml -Path $CredFile -Force
    & icacls $CredFile /inheritance:r /grant:r ($env:USERNAME + ':F') 2>$null | Out-Null
}
function Do-Login {
    $u = [string]$Srv.user
    $sec = Read-Host ('输入 ' + $u + '@' + $Srv.host + ' 的密码') -AsSecureString
    $cred = New-Object System.Management.Automation.PSCredential($u, $sec)
    $pwd = Get-PasswordString $cred
    Write-Log '连接中（先校验主机密钥，不通过不会继续）…'
    $fp = $null
    try { $fp = [HfSsh]::Probe([string]$Srv.host, [int]$Srv.port, $u, $pwd) }
    catch { Write-Log ('连接/认证失败：' + $_.Exception.Message); return 1 }
    if (-not $fp) { Write-Log '未能获取主机指纹，拒绝继续'; return 1 }
    $old = Get-TrustedFp
    if ($old) {
        if ($old -ne $fp) { Write-Log ('主机指纹不匹配！已保存 ' + $old + ' 本次 ' + $fp + ' —— 拒绝登录'); return 1 }
        Write-Log ('主机指纹与已保存一致：' + $fp)
    } else {
        Write-Host ''; Write-Host '首次连接，请核对主机指纹：'
        Write-Host ('  SHA256  ' + $fp)
        $ans = Read-Host '确认无误输入 y 保存该指纹，其它键取消'
        if ($ans -ne 'y') { Write-Log '用户取消，未保存指纹与凭据'; return 1 }
        if (-not (Test-Path $CredDir)) { New-Item -ItemType Directory -Path $CredDir -Force | Out-Null }
        Set-Content -Path $FpFile -Value $fp -Encoding ASCII
        Write-Log ('已保存主机指纹：' + $fp)
    }
    Save-Credential $cred
    Write-Log ('登录成功并已保存加密凭据（DPAPI）：' + $CredFile)
    $r = Invoke-HfSSH 'hostname; whoami'
    Write-Log ('远端：' + $r.Out.Trim())
    return 0
}
function Do-Logout {
    if (Test-Path $CredFile) { Remove-Item -Force $CredFile }
    if ($PurgeHostKey -and (Test-Path $FpFile)) { Remove-Item -Force $FpFile; Write-Log '已删除主机指纹' }
    Write-Log '已注销：已删除本地登录凭据（主机指纹保留）。'
    return 0
}
function Do-WhoAmI {
    $cred = Get-SavedCredential
    if (-not $cred) { Write-Host '认证状态：未登录（请执行 .\hf.ps1 login）'; return 0 }
    Write-Host ('已保存凭据用户：' + $cred.UserName + ' @ ' + $Srv.host + ':' + $Srv.port)
    Write-Host ('凭据文件：' + $CredFile + '（DPAPI 加密）')
    $fp = Get-TrustedFp
    if ($fp) { Write-Host ('已信任主机指纹：' + $fp) } else { Write-Host '未保存主机指纹（请重新 login）' }
    $r = Invoke-HfSSH 'hostname; whoami'
    Write-Host ('连接测试：' + $r.Out.Trim())
    return 0
}

function Invoke-GitFetch {
    $spec = 'refs/heads/' + $Cfg.branch + ':refs/remotes/origin/' + $Cfg.branch
    & git -C $Cfg.repoDir fetch origin $spec 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { return $true }
    $sha = (& git -C $Cfg.repoDir rev-parse ('origin/' + $Cfg.branch) 2>$null | Out-String).Trim()
    $dt = (& git -C $Cfg.repoDir log -1 --format=%ci ('origin/' + $Cfg.branch) 2>$null | Out-String).Trim()
    Write-Log ('GitHub 更新失败：使用本地缓存 origin/' + $Cfg.branch + ' 提交 ' + $sha + ' (' + $dt + ')')
    return $false
}
function Get-RepoZips {
    $out = & git -C $Cfg.repoDir -c core.quotepath=false ls-tree -r -l ('origin/' + $Cfg.branch) -- scripts 2>$null
    $list = @()
    foreach ($line in $out) {
        if ($line -notmatch '\.zip$') { continue }
        $parts = $line -split "`t", 2; if ($parts.Count -lt 2) { continue }
        $meta = $parts[0] -split '\s+'; $size = 0
        if ($meta.Count -ge 4) { [void][int64]::TryParse($meta[3], [ref]$size) }
        $list += [pscustomobject]@{ Path = $parts[1]; Size = $size }
    }
    return $list
}
function Resolve-PackageZip([string]$n) {
    $zips = Get-RepoZips
    foreach ($z in $zips) { if ([IO.Path]::GetFileNameWithoutExtension($z.Path) -ieq $n) { return $z } }
    foreach ($z in $zips) { if ((Split-Path -Leaf (Split-Path -Parent $z.Path)) -ieq $n) { return $z } }
    foreach ($z in $zips) { if ($z.Path -like ('*' + $n + '*')) { return $z } }
    return $null
}
function Export-GitBlob([string]$repoRelPath, [string]$dest) {
    $spec = 'origin/' + $Cfg.branch + ':' + $repoRelPath
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'git'; $psi.Arguments = '-C "' + $Cfg.repoDir + '" show "' + $spec + '"'
    $psi.RedirectStandardOutput = $true; $psi.UseShellExecute = $false
    $p = [System.Diagnostics.Process]::Start($psi)
    $fs = [IO.File]::Create($dest); $p.StandardOutput.BaseStream.CopyTo($fs); $fs.Close(); $p.WaitForExit()
    return $p.ExitCode
}
function Test-ZipFile([string]$path, [int64]$expectBytes) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
    try {
        $z = [System.IO.Compression.ZipFile]::OpenRead($path); $n = $z.Entries.Count; $tops = @()
        foreach ($e in $z.Entries) { $s = ($e.FullName -split '/')[0]; if ($s -and ($tops -notcontains $s)) { $tops += $s } }
        $z.Dispose(); $len = (Get-Item $path).Length
        return @{ OK = (($n -gt 0) -and ($expectBytes -le 0 -or $len -eq $expectBytes)); Entries = $n; Bytes = $len; Tops = $tops }
    } catch { return @{ OK = $false; Entries = 0; Bytes = 0; Tops = @() } }
}

function Do-Send([string]$n) {
    Write-Log ('== send ' + $n + ' ==')
    [void](Invoke-GitFetch)
    $z = Resolve-PackageZip $n
    if (-not $z) { Write-Log ('仓库里没有 ' + $n + ' 对应的 zip'); return 1 }
    if (-not (Test-Path $Cfg.pkgDir)) { New-Item -ItemType Directory -Path $Cfg.pkgDir | Out-Null }
    $localZip = Join-Path $Cfg.pkgDir ([IO.Path]::GetFileName($z.Path)); $tmp = $localZip + '.part'
    if ((Export-GitBlob $z.Path $tmp) -ne 0) { Write-Log 'git show 导出失败'; return 1 }
    $v = Test-ZipFile $tmp $z.Size
    if (-not $v.OK) { Write-Log 'zip 校验失败'; return 1 }
    Move-Item -Force $tmp $localZip
    Write-Log ('zip 校验通过：' + $v.Entries + ' 条目 ' + $v.Bytes + ' B SHA256 ' + (Get-FileHash -Algorithm SHA256 $localZip).Hash)
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $inc = $Srv.base + '/' + $Srv.incoming + '/' + $n
    $rdir = $Srv.base + '/' + $Srv.runs + '/' + $n + '/' + $stamp
    $r1 = Invoke-HfSSH ("mkdir -p '" + $inc + "' && echo MKDIR_OK")
    if ($r1.Out -notmatch 'MKDIR_OK') { Write-Log ('SSH 失败：' + $r1.Out.Trim()); return 1 }
    $rzip = $inc + '/' + $stamp + '.zip'
    if (-not (Send-FileToServer $localZip $rzip)) { return 1 }
    $r3 = Invoke-HfSSH ("mkdir -p '" + $rdir + "' && python3 -m zipfile -e '" + $rzip + "' '" + $rdir + "' && echo UNZIP_OK && ls -1 '" + $rdir + "'")
    if ($r3.Out -notmatch 'UNZIP_OK') { Write-Log ('解压失败：' + $r3.Out.Trim()); return 1 }
    $inner = $rdir; if ($v.Tops.Count -ge 1) { $inner = $rdir + '/' + $v.Tops[0] }
    Write-Log ('超算目录：' + $rdir)
    $hints = @{
        'task_cpu_a' = 'bash start.sh inspect    ; 确认后 bash start.sh scan'
        'task_cpu_b'      = 'bash start.sh inspect    ; 确认后 bash start.sh task_cpu_b'
        'task_gpu_d'      = 'bash start.sh smoke      ; 确认后 bash start.sh full'
        'task_vasp_c'     = 'bash start.sh inspect    ; 确认后 bash start.sh check92'
        'task_check'   = 'bash start.sh smoke      ; 正式 bash start.sh full'
        'task_gpu_e'      = 'bash start.sh smoke      ; 正式 bash start.sh full'
        'task_gpu_f'     = 'bash start.sh smoke      ; 正式 bash start.sh full'
    }
    $hint = $hints[$n]; if (-not $hint) { $hint = 'bash start.sh inspect（以该目录 README 为准）' }
    Write-Host ''; Write-Host '--- 复制以下命令执行（脚本不会自动执行）---'
    Write-Host ('cd "' + $inner + '"'); Write-Host $hint; Write-Host '----------------------------------------------'
    return 0
}

function Do-Status([string]$n) {
    $tpl = @'
BASE='{{BASE}}'; NAME='{{NAME}}'; RUNS='{{RUNS}}'
echo "=== HOST ==="; hostname; date '+%F %T'
echo "=== DIRS ==="
for d in "$BASE/$RUNS/$NAME" "$BASE/$NAME" "$BASE/$NAME"* "$BASE"/*"$NAME"*; do [ -e "$d" ] && echo "$d"; done | sort -u | head -10
echo "=== PROCS ==="
ps -eo pid,etimes,pcpu,pmem,rss,args --sort=-pcpu 2>/dev/null | grep -E 'vasp_|gpumd|mpirun' | grep -v grep | head -12
echo "=== GPU ==="
nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader 2>/dev/null | head -8
echo "=== RUNS ==="
ls -1t "$BASE/$RUNS/$NAME" 2>/dev/null | head -8
ls -1dt "$BASE/$NAME"* 2>/dev/null | head -5
echo "=== RECENT ==="
find "$BASE/$RUNS/$NAME" "$BASE/$NAME" "$BASE/$NAME"* -maxdepth 4 -type f \( -name vasp.log -o -name OSZICAR -o -name log -o -name status.log -o -name thermo.out -o -name '*.tar.gz' \) -printf '%T@|%s|%p\n' 2>/dev/null | sort -t'|' -k1,1nr | head -12
echo "=== TAIL ==="
for f in $(find "$BASE/$RUNS/$NAME" "$BASE/$NAME" "$BASE/$NAME"* -maxdepth 4 -type f \( -name vasp.log -o -name OSZICAR -o -name log -o -name status.log -o -name thermo.out \) 2>/dev/null | head -4); do echo "-- $f"; tail -3 "$f"; done
echo "=== JUDGE ==="
P=$(ps -eo args | grep -E 'vasp_|gpumd' | grep -v grep | grep -c "$NAME")
R=$(find "$BASE/$RUNS/$NAME" "$BASE/$NAME" "$BASE/$NAME"* -maxdepth 5 -name '*.tar.gz' 2>/dev/null | wc -l)
echo "matching_process=$P reports=$R"
'@
    $cmd = $tpl.Replace('{{BASE}}', $Srv.base).Replace('{{RUNS}}', $Srv.runs).Replace('{{NAME}}', $n)
    $r = Invoke-HfSSH $cmd
    Write-Host $r.Out
    if ($r.Out -match 'matching_process=(\d+)\s+reports=(\d+)') {
        $p = [int]$Matches[1]; $rep = [int]$Matches[2]
        if ($p -gt 0) { Write-Log ('判定：运行中（进程 ' + $p + '）') }
        elseif ($rep -gt 0) { Write-Log ('判定：未见进程，已有报告 ' + $rep + ' 个（可能已完成）') }
        else { Write-Log '判定：未见进程/报告（未开始或失败）' }
    }
    return 0
}

function Do-FetchLocal([string]$n) {
    Write-Log '-Offline：从本地 服务器备份文件 复制历史报告'
    if (-not (Test-Path $Cfg.backupDir)) { Write-Log '备份目录不存在'; return 1 }
    $cand = @(Get-ChildItem -Path $Cfg.backupDir -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -like ('*' + $n + '*report*') -and $_.Name -like '*.tar.gz' } | Sort-Object LastWriteTime -Descending)
    if ($cand.Count -eq 0) { Write-Log '本地备份没有对应报告'; return 1 }
    $src = $cand[0]
    $dstDir = Join-Path (Join-Path $Cfg.resultDir $n) ((Get-Date -Format 'yyyyMMdd_HHmmss') + '_offline')
    New-Item -ItemType Directory -Path $dstDir -Force | Out-Null
    Copy-Item $src.FullName (Join-Path $dstDir $src.Name) -Force
    Write-Log ('已复制（离线）：' + (Join-Path $dstDir $src.Name)); return 0
}
function Do-Fetch([string]$n) {
    if ($Offline) { return (Do-FetchLocal $n) }
    $tpl = @'
BASE='{{BASE}}'; NAME='{{NAME}}'; RUNS='{{RUNS}}'
find "$BASE/$RUNS/$NAME" "$BASE/$NAME" "$BASE/$NAME"* -maxdepth 5 -type f -name '*.tar.gz' -printf '%T@|%s|%p\n' 2>/dev/null | sort -t'|' -k1,1nr | head -20
'@
    $cmd = $tpl.Replace('{{BASE}}', $Srv.base).Replace('{{RUNS}}', $Srv.runs).Replace('{{NAME}}', $n)
    $r = Invoke-HfSSH $cmd
    $lines = @($r.Out -split "`r?`n" | Where-Object { $_ -match '^\d+(\.\d+)?\|' })
    if ($lines.Count -eq 0) { Write-Log ('服务器没找到 ' + $n + ' 的 *.tar.gz；' + $r.Out.Trim()); return 1 }
    $full = @($lines | Where-Object { $_ -notmatch 'smoke' }); $smk = @($lines | Where-Object { $_ -match 'smoke' })
    if ($Smoke) { $lines = $smk } else { $lines = $full; if ($lines.Count -eq 0 -and $smk.Count -gt 0) { Write-Log '只有 smoke 短测报告；确实要下载请加 -Smoke'; return 1 } }
    if ($lines.Count -eq 0) { Write-Log '没有符合的报告'; return 1 }
    $b = $lines[0] -split '\|', 3; $rp = $b[2]; $rs = [int64]$b[1]
    Write-Log ('取最新完整报告：' + $rp + '  ' + $rs + ' B')
    $dstDir = Join-Path (Join-Path $Cfg.resultDir $n) (Get-Date -Format 'yyyyMMdd_HHmmss')
    New-Item -ItemType Directory -Path $dstDir -Force | Out-Null
    $dst = Join-Path $dstDir (Split-Path -Leaf $rp)
    if (-not (Get-FileFromServer $rp $dst)) { return 1 }
    if ((Get-Item $dst).Length -ne $rs) { Write-Log '大小不一致'; return 1 }
    Write-Log ('已下载：' + $dst + '  SHA256 ' + (Get-FileHash -Algorithm SHA256 $dst).Hash)
    if (-not $LocalOnly) { [void](Archive-Result $n $dstDir) }
    return 0
}

function Do-List {
    Write-Host '=== GitHub 计算包 ==='
    [void](Invoke-GitFetch)
    foreach ($z in (Get-RepoZips)) { Write-Host ('  {0,-42} {1,9} B' -f $z.Path, $z.Size) }
    Write-Host '=== 超算任务目录 ==='
    $tpl = @'
BASE='{{BASE}}'; RUNS='{{RUNS}}'; INC='{{INC}}'
echo '[runs]'; ls -1t "$BASE/$RUNS" 2>/dev/null | head -20
echo '[incoming]'; ls -1t "$BASE/$INC" 2>/dev/null | head -20
echo '[base]'; ls -1dt "$BASE"/*/ 2>/dev/null | sed "s|$BASE/||" | head -15
'@
    $cmd = $tpl.Replace('{{BASE}}', $Srv.base).Replace('{{RUNS}}', $Srv.runs).Replace('{{INC}}', $Srv.incoming)
    $r = Invoke-HfSSH $cmd
    Write-Host $r.Out.Trim(); return 0
}

function Do-Nodes([string]$app = '') {
    $nodes = @($Cfg.allowedNodes)
    if ($nodes.Count -eq 0) { return 0 }
    $nl = ($nodes -join ' ')
    $tpl = @'
NODES="{{NODES}}"
T=$(mktemp -d); i=0
for n in $NODES; do
  i=$((i+1)); f=$(printf "%s/%02d" "$T" $i)
  (
  echo "###NODE $n"
  timeout 20 ssh -o BatchMode=yes -o ConnectTimeout=8 "$n" 'bash -s' <<'ZZEOF' 2>/dev/null
H=$(hostname)
MD=$(grep -m1 -i 'model name' /proc/cpuinfo 2>/dev/null | awk -F: '{gsub(/^ +/,"",$2); print $2}')
PH=$(lscpu -p=Core,Socket 2>/dev/null | grep -v '^#' | sort -u | wc -l | tr -d ' ')
[ "$PH" = "0" -o -z "$PH" ] && PH=$(lscpu 2>/dev/null | awk -F: '/Core\(s\) per socket/{gsub(/ /,"",$2);c=$2} /^Socket\(s\)/{gsub(/ /,"",$2);s=$2} END{if(c&&s) print c*s; else print 0}')
LO=$(lscpu 2>/dev/null | awk -F: '/^CPU\(s\)/{gsub(/ /,"",$2); print $2; exit}')
VI=$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc 2>/dev/null)
LD=$(uptime | sed 's/.*load average: //')
MT=$(free -g | awk '/^Mem:/{print $2}')
MA=$(free -g | awk '/^Mem:/{print $7}')
GPU=$(nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total --format=csv,noheader 2>/dev/null | tr '\n' ';')
echo "HOST=$H"; echo "MODEL=$MD"; echo "PHYS=$PH"; echo "LOG=$LO"; echo "VIS=$VI"; echo "LOAD=$LD"; echo "MEMT=$MT"; echo "MEMA=$MA"; echo "GPU=$GPU"
echo "PSBEGIN"
ps -eo pid,comm,etimes,pcpu,rss,args --no-headers 2>/dev/null
echo "PSEND"
ZZEOF
  echo "###ENDNODE $n"
  ) > "$f" 2>&1 &
done
wait
cat "$T"/* 2>/dev/null
rm -rf "$T"
'@
    $cmd = $tpl.Replace('{{NODES}}', $nl)
    $r = Invoke-HfSSH $cmd
    $out = $r.Out
    $blocks = [regex]::Split($out, '(?m)^###NODE ')
    $data = @()
    foreach ($b in $blocks) {
        if (-not $b.Trim()) { continue }
        $ls = $b -split "`r?`n"
        $node = $ls[0].Trim()
        $h = @{ node = $node; model = ''; phys = 0; log = 0; vis = 0; load = ''; memt = 0; mema = 0; gpu = ''; comp = @(); other = 0.0 }
        $inps = $false
        foreach ($l in $ls[1..($ls.Count - 1)]) {
            if ($l -eq 'PSBEGIN') { $inps = $true; continue }
            if ($l -eq 'PSEND') { $inps = $false; continue }
            if (-not $inps) {
                if ($l -match '^(\w+)=(.*)$') {
                    $k = $Matches[1]; $v = $Matches[2].Trim()
                    if ($k -eq 'HOST') { $h.host = $v }
                    elseif ($k -eq 'MODEL') { $h.model = $v }
                    elseif ($k -eq 'PHYS') { $h.phys = [int]$v }
                    elseif ($k -eq 'LOG') { $h.log = [int]$v }
                    elseif ($k -eq 'VIS') { $h.vis = [int]$v }
                    elseif ($k -eq 'LOAD') { $h.load = $v }
                    elseif ($k -eq 'MEMT') { $h.memt = [int]$v }
                    elseif ($k -eq 'MEMA') { $h.mema = [int]$v }
                    elseif ($k -eq 'GPU') { $h.gpu = $v }
                }
            } else {
                if ($l -notmatch '^\s*\d+\s+\S+\s+\d+\s+[\d.]+\s+\d+') { continue }
                $t = $l.Trim() -split '\s+', 6
                if ($t.Count -lt 5) { continue }
                $comm = $t[1]
                if ($comm -match '^(vasp_std|vasp_gam|vasp_ncl|vasp|gpumd|nep)$') { $h.comp += [pscustomobject]@{ comm = $comm; et = [int]$t[2]; cpu = [double]$t[3] } }
                elseif ($comm -notmatch '^(mpirun|mpiexec|srun)$' -and [double]$t[3] -ge 20) { $h.other += [double]$t[3] }
            }
        }
        $data += [pscustomobject]$h
    }
    Write-Host ''
    Write-Host '================ 超算资源监控 ================'
    Write-Host ''
    Write-Host ('{0,-8} {1,-26} {2,5} {3,5} {4,6} {5,8} {6,7} {7,5}  {8}' -f '节点', 'CPU型号', '物理核', '逻辑核', '计算进程', '预计剩余', '可用内存', '负载', 'GPU')
    foreach ($d in $data) {
        if ($d.phys -le 0) { Write-Host ('{0,-8} {1,-26} 连接失败/无响应' -f $d.node, '-'); continue }
        $est = [math]::Max(0, $d.phys - $d.comp.Count - [int][math]::Round($d.other / 100.0))
        $g = '无'; if ($d.gpu -and $d.gpu.Trim()) { $g = ($d.gpu -split ';')[0].Split(',')[0].Trim() }
        $ld = ''; if ($d.load) { $ld = ($d.load -split ',')[0].Trim() }
        Write-Host ('{0,-8} {1,-26} {2,5} {3,5} {4,6} {5,8} {6,7} {7,5}  {8}' -f $d.node, $d.model, $d.phys, $d.log, $d.comp.Count, ('≈' + $est), ($d.mema.ToString() + 'G'), $ld, $g)
    }
    foreach ($d in $data) { if ($d.gpu -and $d.gpu.Trim()) { Write-Host ('  ' + $d.node + ' GPU: ' + $d.gpu.Trim()) } }
    Write-Host ''
    Write-Host '=============== 当前计算任务 ==============='
    Write-Host ''
    Write-Host ('{0,-8} {1,-12} {2,6} {3,12}' -f '节点', '程序', '进程数', '已运行时间')
    foreach ($d in $data) {
        if ($d.comp.Count -eq 0) { continue }
        $g = $d.comp | Group-Object comm
        foreach ($gg in $g) {
            $mx = ($gg.Group | Measure-Object et -Maximum).Maximum
            $ts = ([TimeSpan]::FromSeconds($mx)).ToString('hh\:mm\:ss')
            Write-Host ('{0,-8} {1,-12} {2,6} {3,12}' -f $d.node, $gg.Name, $gg.Count, $ts)
        }
    }
    if ($app) {
        $need = @{ task_cpu_a = @{ cpu = 20; gpu = 0 }; task_cpu_b = @{ cpu = 20; gpu = 0 }; task_vasp_c = @{ cpu = 20; gpu = 0 }; task_vasp_a = @{ cpu = 20; gpu = 0 }; task_gpu_d = @{ cpu = 1; gpu = 1 }; task_check = @{ cpu = 1; gpu = 1 }; task_gpu_e = @{ cpu = 1; gpu = 1 }; task_gpu_f = @{ cpu = 1; gpu = 1 } }
        $nd = @{ cpu = 20; gpu = 0 }; if ($need.ContainsKey($app)) { $nd = $need[$app] }
        Write-Host ''
        Write-Host '=============== 提交建议 ==================='
        Write-Host ''
        Write-Host ('当前任务 ' + $app)
        Write-Host ('需求 CPU ' + $nd.cpu + ' 核 / GPU ' + $(if ($nd.gpu) { '1 块' } else { '无' }))
        Write-Host ''
        foreach ($d in $data) {
            if ($d.phys -le 0) { Write-Host ('{0,-8} ⚪ 未连接' -f $d.node); continue }
            $est = [math]::Max(0, $d.phys - $d.comp.Count - [int][math]::Round($d.other / 100.0))
            $hasgpu = ($d.gpu -and $d.gpu.Trim())
            $c = '🟢 可提交'
            if ($nd.gpu -and -not $hasgpu) { $c = '🔴 资源不足' }
            elseif ($est -lt $nd.cpu) { $c = '🔴 资源不足' }
            elseif ($d.comp.Count -gt 0 -or $d.other -gt 50) { $c = '🟡 需确认' }
            Write-Host ('{0,-8} {1}' -f $d.node, $c)
        }
    }
    Write-Host ''
    return 0
}

$TaskFile = Join-Path $ScriptDir 'tasks.json'
function Get-StartPlan([string]$n) {
    $map = @{
        'task_cpu_a' = @{ pre = 'inspect'; prod = 'scan' }
        'task_cpu_b'      = @{ pre = 'inspect'; prod = 'task_cpu_b' }
        'task_gpu_d'      = @{ pre = 'smoke';   prod = 'full' }
        'task_vasp_c'     = @{ pre = 'inspect'; prod = 'check92' }
        'task_check'   = @{ pre = 'smoke';   prod = 'full' }
        'task_gpu_e'      = @{ pre = 'smoke';   prod = 'full' }
        'task_gpu_f'     = @{ pre = 'smoke';   prod = 'full' }
    }
    if ($map.ContainsKey($n)) { return $map[$n] }
    return @{ pre = 'inspect'; prod = 'full' }
}
function Get-Tasks {
    if (-not (Test-Path $TaskFile)) { return @() }
    try { $x = Get-Content -Raw -Encoding UTF8 $TaskFile | ConvertFrom-Json; return @($x) } catch { return @() }
}
function Add-Task($rec) {
    $all = @(Get-Tasks); $all += $rec
    ($all | ConvertTo-Json -Depth 4) | Set-Content -Path $TaskFile -Encoding UTF8
}
function Get-RemoteRunDir([string]$n) {
    $tpl = @'
BASE='{{BASE}}'; NAME='{{NAME}}'
D=""
for c in $(ls -1dt "$BASE/runs/$NAME"/*/ 2>/dev/null); do
  if [ -f "$c/start.sh" ]; then D="$c"; break; fi
  s=$(ls -d "$c"*/ 2>/dev/null | head -1)
  if [ -n "$s" ] && [ -f "$s/start.sh" ]; then D="$s"; break; fi
done
if [ -z "$D" ] && [ -d "$BASE/$NAME" ]; then
  if [ -f "$BASE/$NAME/start.sh" ]; then D="$BASE/$NAME/"; fi
  for c in $(ls -1dt "$BASE/$NAME"/run_*/ 2>/dev/null); do if [ -f "$c/start.sh" ]; then D="$c"; break; fi; done
fi
echo "DIR=$D"
'@
    $cmd = $tpl.Replace('{{BASE}}', $Srv.base).Replace('{{NAME}}', $n)
    $r = Invoke-HfSSH $cmd
    if ($r.Out -match 'DIR=(.+)') { return $Matches[1].Trim() }
    return ''
}
function Run-OnNode([string]$node, [string]$bashBody) {
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($bashBody -replace "`r`n", "`n")))
    $inner = 'ssh -o BatchMode=yes -o ConnectTimeout=8 ' + $node + ' "echo ' + $b64 + ' | base64 -d | bash -s"'
    return (Invoke-HfSSH $inner)
}
function Do-Top([string]$node) {
    if (-not $node) { $node = @($Cfg.allowedNodes)[0] }
    if (@($Cfg.allowedNodes) -notcontains $node) { Write-Log ('节点 ' + $node + ' 不在 allowedNodes 中'); return 1 }
    $inner = 'ssh -o BatchMode=yes -o ConnectTimeout=8 ' + $node + ' "top -b -n 1 -o %CPU | head -40"'
    $r = Invoke-HfSSH $inner
    Write-Host $r.Out
    return 0
}

function Do-Start([string]$n, [string]$node) {
    if (-not $n -or -not $node) { Write-Log '用法: hf.cmd start <包名> <节点>'; return 1 }
    if ($node -eq 'admin' -or $node -eq [string]$Srv.host) { Write-Log '严禁在 admin 管理节点运行计算'; return 1 }
    if (@($Cfg.allowedNodes) -notcontains $node) { Write-Log ('节点 ' + $node + ' 不在 allowedNodes 中，拒绝'); return 1 }
    $dir = Get-RemoteRunDir $n
    if (-not $dir) { Write-Log ('找不到 ' + $n + ' 的已上传目录'); return 1 }
    Write-Log ('任务目录: ' + $dir)
    $plan = Get-StartPlan $n
    $chk = 'hostname; echo CPUs=$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc); free -h | sed -n 2p; uptime; ps -eo pid,etimes,pcpu,pmem,args | grep -E "vasp_|gpumd" | grep -v grep | head -10'
    $r = Run-OnNode $node $chk
    Write-Host $r.Out
    if ($r.Out -match [regex]::Escape($dir)) { Write-Log '该目录已有进程在运行，拒绝重复提交'; return 1 }
    if ($r.Out -match 'vasp_|gpumd') { Write-Log '提示：节点上已有其它计算进程，请自行确认资源' }
    Write-Log ('预检查: bash start.sh ' + $plan.pre)
    $r2 = Run-OnNode $node ("cd '" + $dir + "' && bash start.sh " + $plan.pre)
    Write-Host $r2.Out
    $ans = Read-Host ('确认在 ' + $node + ' 启动 ' + $n + ' (bash start.sh ' + $plan.prod + ') ? 输入 y 继续')
    if ($ans -ne 'y') { Write-Log '已取消'; return 0 }
    $r3 = Run-OnNode $node ("cd '" + $dir + "' && bash start.sh " + $plan.prod)
    Write-Host $r3.Out
    $pidv = ''
    if ($r3.Out -match 'PID\s+(\d+)') { $pidv = $Matches[1] }
    Add-Task ([pscustomobject]@{ name = $n; node = $node; dir = $dir; time = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'); pid = $pidv })
    Write-Log ('已记录任务: ' + $n + ' @ ' + $node + ' PID=' + $pidv)
    return 0
}
function Do-Tail([string]$n) {
    $all = @(Get-Tasks)
    if ($n) { $all = @($all | Where-Object { $_.name -eq $n }) }
    if ($all.Count -eq 0) { Write-Log '没有任务记录（先 start 一个任务）'; return 1 }
    $t = $all[-1]
    $inner = 'cd "' + $t.dir + '" 2>/dev/null || exit 1; f=$(ls -1t run_*/*.log run_*/*/*.log run_*/log log vasp.log 2>/dev/null | head -1); echo LOG=$f; [ -n "$f" ] && tail -n 60 "$f"'
    $r = Run-OnNode $t.node $inner
    Write-Host $r.Out
    return 0
}


$script:WtDir = Join-Path $env:USERPROFILE '.hf_assistant\wt_archive'
function Ensure-Worktree {
    $wt = $script:WtDir
    $ref = 'origin/' + $Cfg.branch
    if (-not (Test-Path (Join-Path $wt '.git'))) {
        New-Item -ItemType Directory -Path (Split-Path $wt) -Force | Out-Null
        & git -C $Cfg.repoDir worktree add --detach $wt $ref 2>$null | Out-Null
    }
    if (Test-Path (Join-Path $wt '.git')) {
        & git -C $wt fetch origin ($Cfg.branch) 2>$null | Out-Null
        & git -C $wt reset --hard $ref 2>$null | Out-Null
        return $wt
    }
    return $null
}
function Archive-Result([string]$name, [string]$localDir) {
    $rep = @(Get-ChildItem -Path $localDir -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '*.tar.gz' }) | Select-Object -First 1
    if (-not $rep) { Write-Log '没有可归档的报告文件'; return $false }
    $sha = (Get-FileHash -Algorithm SHA256 $rep.FullName).Hash
    $size = $rep.Length
    $wt = Ensure-Worktree
    if (-not $wt) { Write-Log '无法准备归档 worktree'; return $false }
    $baseDir = Join-Path $wt '计算结果'
    $found = $null
    if (Test-Path $baseDir) {
        # 不用中文 pathspec（PS 5.1 传参到 git 会按 ANSI 编码）；改为整树列表 + 正则匹配后缀
        $treeTxt = (& git -C $wt -c core.quotepath=false ls-tree -r --name-only HEAD 2>$null | Out-String)
        $treeLines = @($treeTxt -split "`r?`n")
        foreach ($m in @(Get-ChildItem -Path $baseDir -Recurse -Filter 'metadata.json' -ErrorAction SilentlyContinue)) {
            $txt = Get-Content -Raw -Encoding UTF8 $m.FullName
            if ($txt -notmatch [regex]::Escape($sha)) { continue }
            $mdir = Split-Path -Parent $m.FullName
            $leaf = Split-Path -Leaf $mdir
            $pat = '/' + [regex]::Escape($name) + '/' + [regex]::Escape($leaf) + '/[^/]+\.tar\.gz$'
            $hasTar = @($treeLines | Where-Object { $_ -match $pat }).Count -gt 0
            $claims = ($txt -match '"report_archived"\s*:\s*true')
            if ($hasTar -or (-not $claims)) { $found = $m.FullName; break }
            Write-Log ('同 SHA256 的 metadata 缺少报告文件，重新补档: ' + $mdir)
        }
    }
    if ($found) { Write-Log ('相同 SHA256 报告已归档，跳过: ' + $found); return $true }
    $raw = Split-Path -Leaf $localDir
    $stamp2 = $raw
    if ($raw -match '^(\d{4})(\d{2})(\d{2})_(\d{6})(.*)$') { $stamp2 = $Matches[1] + '-' + $Matches[2] + '-' + $Matches[3] + '_' + $Matches[4] + $Matches[5] }
    $dst = Join-Path $baseDir (Join-Path $name $stamp2)
    New-Item -ItemType Directory -Path $dst -Force | Out-Null
    $limit = 5MB
    $archived = $false
    $rel = '计算结果/' + $name + '/' + $stamp2
    if ($size -le $limit) {
        Copy-Item $rep.FullName (Join-Path $dst $rep.Name) -Force
        $relTar = $rel + '/' + $rep.Name
        # 仓库 .gitignore 忽略 *.tar.gz，小报告需要 -f 强制入库（>5MB 的不入库）
        & git -C $wt add -f -- $relTar 2>$null | Out-Null
        [void](& git -C $wt ls-files --error-unmatch -- $relTar 2>$null | Out-String)
        if ($LASTEXITCODE -eq 0) { $archived = $true } else { Write-Log ('警告：报告未能加入暂存区: ' + $relTar) }
    }
    $task = @(Get-Tasks | Where-Object { $_.name -eq $name }) | Select-Object -Last 1
    $baseCommit = (& git -C $wt rev-parse HEAD 2>$null | Out-String).Trim()
    $meta = [ordered]@{
        task_name       = $name
        node            = $(if ($task) { $task.node } else { $null })
        submit_time     = $(if ($task) { $task.time } else { $null })
        download_time   = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
        run_dir         = $(if ($task) { $task.dir } else { $null })
        package_commit  = $(if ($baseCommit) { $baseCommit } else { $null })
        report_sha256   = $sha
        report_size     = $size
        status          = $null
        report_archived = $archived
    }
    $json = $meta | ConvertTo-Json -Depth 4
    [System.IO.File]::WriteAllText((Join-Path $dst 'metadata.json'), ($json + "`n"), $Utf8NoBom)
    if (-not $archived) { Write-Log ('报告 ' + $size + ' B 超过 5MB 或未入暂存区，仅归档 metadata.json') }
    & git -C $wt add -- ($rel + '/metadata.json') 2>$null | Out-Null
    $co = (& git -C $wt commit -m ('归档计算结果: ' + $name + ' ' + $stamp2) 2>&1 | Out-String)
    if ($LASTEXITCODE -ne 0) {
        if ($co -match 'nothing to commit|nothing added') { Write-Log ('无新变更可提交: ' + $rel); return $true }
        Write-Log ('提交失败: ' + $co.Trim()); return $false
    }
    $po = & git -C $wt push origin ('HEAD:' + $Cfg.branch) 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { Write-Log ('推送失败（本地结果保留，可稍后 .\hf.cmd sync）: ' + $po.Trim()); return $false }
    $rv = (& git -C $wt rev-parse HEAD 2>$null | Out-String).Trim()
    Write-Log ('已归档并推送: ' + $rel + '  commit=' + $rv)
    return $true
}
function Do-Sync {
    $root = $Cfg.resultDir
    if (-not (Test-Path $root)) { Write-Log '没有 计算结果 目录'; return 1 }
    foreach ($d in @(Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue)) {
        foreach ($s in @(Get-ChildItem -Path $d.FullName -Directory -ErrorAction SilentlyContinue)) {
            if (Test-Path (Join-Path $s.FullName '*.tar.gz')) { [void](Archive-Result $d.Name $s.FullName) }
        }
    }
    return 0
}

function Show-Menu {
    while ($true) {
        $cred = Get-SavedCredential
        $state = '未登录'; if ($cred -and (Get-TrustedFp)) { $state = '已登录' }
        Write-Host ''; Write-Host '========== AtomFlow =========='
        Write-Host ('服务器：' + $Srv.host); Write-Host ('用户：' + $Srv.user); Write-Host ('认证状态：' + $state); Write-Host ''
        Write-Host '[1] 查询节点资源'; Write-Host '[2] 上传计算包'; Write-Host '[3] 查看计算进度'
        Write-Host '[4] 下载计算结果'; Write-Host '[5] 查看历史任务'
        Write-Host '[6] 登录 / 更新密码'; Write-Host '[7] 注销并清除凭据'
        Write-Host '[8] 启动计算任务'; Write-Host '[9] 实时查看计算日志'; Write-Host '[0] 退出程序'; Write-Host ''
        $c = Read-Host '请选择'
        switch ($c) {
            '1' { [void](Do-Nodes) }
            '2' { $n = Read-Host '包名'; if ($n) { [void](Do-Send $n.Trim()) } }
            '3' { $n = Read-Host '包名'; if ($n) { [void](Do-Status $n.Trim()) } }
            '4' { $n = Read-Host '包名'; if ($n) { [void](Do-Fetch $n.Trim()) } }
            '5' { [void](Do-List) }
            '6' { [void](Do-Login) }
            '7' { [void](Do-Logout) }
            '8' { $a = Read-Host '包名 节点 (如 task_vasp_a node07)'; if ($a) { $pp = $a.Trim() -split '\s+'; if ($pp.Count -ge 2) { [void](Do-Start $pp[0] $pp[1]) } else { Write-Host '格式: 包名 节点' } } }
            '9' { $a = Read-Host '包名(可空)'; [void](Do-Tail $a.Trim()) }
            '0' { return }
            default { Write-Host '无效输入' }
        }
    }
}

if ($Command -eq '') { Show-Menu; exit 0 }
switch ($Command.ToLower()) {
    'login'   { exit (Do-Login) }
    'logout'  { exit (Do-Logout) }
    'whoami'  { exit (Do-WhoAmI) }
    'send'    { exit (Do-Send $Name) }
    'status'  { exit (Do-Status $Name) }
    'fetch'   { exit (Do-Fetch $Name) }
    'list'    { exit (Do-List) }
    'nodes'   { exit (Do-Nodes $Name) }
    'start'   { exit (Do-Start $Name $Node) }
    'top'     { exit (Do-Top $Name) }
    'sync'    { exit (Do-Sync) }
    'tail'    { exit (Do-Tail $Name) }
    default   { Write-Host '用法: .\hf.ps1 [login|logout|whoami|nodes|status <名>|send <名>|fetch <名> [-Smoke] [-Offline]|list]（无参数=菜单）' }
}
