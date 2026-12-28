#requires -Version 5.1
<#
  hf_web.ps1 — 科研助手 Web UI 的 PowerShell 桥（仅供 FastAPI 后端调用）
  复用 hf.ps1 的 config.json / _hfssh.cs / DPAPI 凭据 / 主机指纹校验；
  只做白名单动作；只读查询不写远端；不打印凭据或密码。
  输出：最后一行 @@JSON@@{...}
#>
param(
    [Parameter(Mandatory = $true)][string]$Action,
    [string]$Name = '',
    [string]$Node = '',
    [int]$Lines = 200,
    [switch]$Offline
)

$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path          # webui\backend\ps
$BackendDir = Split-Path -Parent $ScriptDir                          # webui\backend
$WebDir = Split-Path -Parent $BackendDir                             # webui
$RootDir = Split-Path -Parent $WebDir                                # 科研助手
if ($env:HF_ASSISTANT_HOME) { $RootDir = $env:HF_ASSISTANT_HOME }    # 桌面 EXE（PyInstaller）模式：由启动器指定
$ConfigPath = Join-Path $RootDir 'config.json'
if ($env:HF_ACTIVE_CONFIG -and (Test-Path $env:HF_ACTIVE_CONFIG)) { $ConfigPath = $env:HF_ACTIVE_CONFIG }

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
try { [Console]::OutputEncoding = $Utf8NoBom } catch {}
$OutputEncoding = $Utf8NoBom

$WebLogDir = Join-Path $WebDir 'logs'
if ($env:HF_WEB_DATA) { $WebLogDir = Join-Path $env:HF_WEB_DATA 'logs' }
if (-not (Test-Path $WebLogDir)) { New-Item -ItemType Directory -Path $WebLogDir -Force | Out-Null }
$WebLog = Join-Path $WebLogDir ('web_' + (Get-Date -Format 'yyyyMMdd') + '.log')

function Write-WebLog([string]$msg) {
    try { Add-Content -Path $WebLog -Value ('[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $msg) -Encoding UTF8 } catch {}
}

function Emit($obj) {
    $json = $obj | ConvertTo-Json -Compress -Depth 8
    [Console]::Out.WriteLine('@@JSON@@' + $json)
}

function Get-Tasks {
    $tf = Join-Path $RootDir 'tasks.json'
    if (-not (Test-Path $tf)) { return @() }
    try { $x = Get-Content -Raw -Encoding UTF8 $tf | ConvertFrom-Json; return @($x) } catch { return @() }
}

# Git for Windows（必须排在 PATH 最前，避开 ucrt64 git 与 schannel 吊销检查问题）
$gitCmd = 'C:\Program Files\Git\cmd'
if (Test-Path $gitCmd) { $env:PATH = $gitCmd + ';' + $env:PATH }

try {
    if (-not (Test-Path $ConfigPath)) { throw '缺少 config.json' }
    $Cfg = Get-Content -Raw -Encoding UTF8 $ConfigPath | ConvertFrom-Json
    $Srv = $Cfg.server
    $Nodes = @($Cfg.allowedNodes)

    # ---------- SSH.NET + 主机指纹校验（与 hf.ps1 相同） ----------
    $m = Get-Module -ListAvailable Posh-SSH | Select-Object -First 1
    $sshnetDll = if ($m) { Join-Path $m.ModuleBase 'Assembly\Renci.SshNet.dll' } else { '' }
    $netstd = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\netstandard.dll'
    try { [void][Reflection.Assembly]::LoadFrom($sshnetDll) } catch { }
    $ad = Split-Path $sshnetDll
    foreach ($d in @('BouncyCastle.Cryptography.dll','System.Memory.dll','System.Buffers.dll','System.Runtime.CompilerServices.Unsafe.dll','System.Numerics.Vectors.dll','Microsoft.Bcl.AsyncInterfaces.dll','System.Threading.Tasks.Extensions.dll','System.Formats.Asn1.dll')) {
        $p2 = Join-Path $ad $d; if (Test-Path $p2) { try { [void][Reflection.Assembly]::LoadFrom($p2) } catch { } }
    }
    if (-not ('HfSsh' -as [type])) {
        Add-Type -Path (Join-Path $RootDir '_hfssh.cs') -ReferencedAssemblies @($sshnetDll, $netstd)
    }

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

    function Get-SavedCredential {
        if (-not (Test-Path $CredFile)) { return $null }
        try { return (Import-Clixml -Path $CredFile) } catch { return $null }
    }
    function Get-PasswordString($cred) {
        $b = $cred.Password.Copy()
        return [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($b))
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
            if ([string]$cred.UserName -and ([string]$cred.UserName -ne [string]$Srv.user)) {
                throw ('已保存凭据用户名（' + [string]$cred.UserName + '）与当前用户名不一致，请重新输入密码')
            }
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
            try {
                $jc = Import-Clixml -Path $JumpCredFile
                return (Get-PasswordString $jc)
            } catch { return $null }
        }
        return $null
    }
    function Get-TrustedFp {
        if (Test-Path $FpFile) { return (Get-Content $FpFile -Raw).Trim() }
        return $null
    }
    function Get-JumpTrustedFp {
        if (Test-Path $JumpFpFile) { return (Get-Content $JumpFpFile -Raw).Trim() }
        return $null
    }
    function Invoke-HfSSH([string]$bashScript) {
        $pwd = $null
        try { $pwd = Get-AuthPassword } catch { return @{ Code = 255; Out = $_.Exception.Message } }
        if (-not $pwd) { return @{ Code = 255; Out = '未登录：请先连接服务器（缺少密码）' } }
        $fp = Get-TrustedFp
        if (-not $fp) { return @{ Code = 255; Out = '未信任主机指纹：请重新连接并由你核对指纹' } }
        $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($bashScript -replace "`r`n", "`n")))
        if ($JumpEnabled) {
            $jfp = Get-JumpTrustedFp
            if (-not $jfp) { return @{ Code = 255; Out = '未信任跳板机主机指纹：请重新连接并由你核对指纹' } }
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

    function Get-SftpAuth {
        $pwd = $null
        try { $pwd = Get-AuthPassword } catch { throw $_.Exception.Message }
        if (-not $pwd) { throw '未登录：请先连接服务器（缺少密码）' }
        $fp = Get-TrustedFp
        if (-not $fp) { throw '未信任主机指纹：请重新连接并由你核对指纹' }
        $o = @{ pwd = $pwd; fp = $fp; jump = $false }
        if ($JumpEnabled) {
            $jfp = Get-JumpTrustedFp
            if (-not $jfp) { throw '未信任跳板机主机指纹' }
            $jpwd = Get-JumpPassword
            if (-not $jpwd) { throw '缺少跳板机密码' }
            $o.jump = $true; $o.jfp = $jfp; $o.jpwd = $jpwd
        }
        return $o
    }
    function Get-SftpLines([string]$remotePath, $auth) {
        if ($auth.jump) {
            $raw = [HfSsh]::ListFilesJump([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $auth.pwd, $auth.fp, $JumpHost, $JumpPort, $JumpUser, $auth.jpwd, $auth.jfp, $remotePath)
        } else {
            $raw = [HfSsh]::ListFiles([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $auth.pwd, $auth.fp, $remotePath)
        }
        $raw = [string]$raw
        if ($raw.StartsWith('ERR|')) { throw ('SFTP 列表失败: ' + $raw.Substring(4)) }
        return @($raw -split "`r?`n" | Where-Object { $_ -and $_.Trim() })
    }
    function Get-SftpEntries([string]$remotePath, $auth) {
        $list = @()
        foreach ($ln in @(Get-SftpLines $remotePath $auth)) {
            $p = $ln -split '\|', 4
            if ($p.Count -lt 4) { continue }
            $t = $p[0]; $nm = $p[3]
            if ($nm -eq '.' -or $nm -eq '..') { continue }
            if ($t -eq 'L') { continue }  # 不跟随符号链接
            $dt = ''
            try { $dt = ([datetime]::Parse($p[2]).ToLocalTime().ToString('yyyy-MM-dd HH:mm:ss')) } catch { $dt = [string]$p[2] }
            $list += @{ single = ($t -eq 'S'); name = $nm; type = $(if ($t -eq 'D') { 'dir' } else { 'file' }); size = [int64]$p[1]; mtime = $dt }
        }
        return $list
    }
    function Send-FileToServer([string]$local, [string]$remote, [bool]$overwrite = $true) {
        if (-not (Test-Path -LiteralPath $local -PathType Leaf)) { throw '本地上传包不存在' }
        $auth = Get-SftpAuth
        if ($auth.jump) {
            if ($overwrite) {
                $ok = [HfSsh]::UploadJump([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $auth.pwd, $auth.fp, $JumpHost, $JumpPort, $JumpUser, $auth.jpwd, $auth.jfp, $local, $remote)
            } else {
                $ok = [HfSsh]::UploadJump([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $auth.pwd, $auth.fp, $JumpHost, $JumpPort, $JumpUser, $auth.jpwd, $auth.jfp, $local, $remote, $false)
            }
        } else {
            if ($overwrite) {
                $ok = [HfSsh]::Upload([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $auth.pwd, $auth.fp, $local, $remote)
            } else {
                $ok = [HfSsh]::Upload([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $auth.pwd, $auth.fp, $local, $remote, $false)
            }
        }
        if (-not $ok) { throw 'SFTP 计算包上传失败，请核对主机指纹、连接及目录写入权限' }
    }
    function Save-SftpFile([string]$remote, [string]$local, $auth) {
        $dir = Split-Path -Parent $local
        if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        if ($auth.jump) {
            $ok = [HfSsh]::DownloadJump([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $auth.pwd, $auth.fp, $JumpHost, $JumpPort, $JumpUser, $auth.jpwd, $auth.jfp, $remote, $local)
        } else {
            $ok = [HfSsh]::Download([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $auth.pwd, $auth.fp, $remote, $local)
        }
        if (-not $ok) { throw ('SFTP 下载失败: ' + $remote) }
    }
    function Test-SafeRel([string]$rel) {
        if (-not $rel -or $rel -match '\\' -or $rel -match '(^|/)\.\.(/|$)' -or $rel.StartsWith('/') -or $rel -match ':') { throw ('路径不合法: ' + $rel) }
        foreach ($seg in @($rel -split '/')) {
            if (-not $seg -or $seg -eq '.' -or $seg -eq '..') { throw ('路径不合法: ' + $rel) }
            if ($seg -match '[<>"|?*\x00-\x1f]' -or $seg.EndsWith('.') -or $seg.EndsWith(' ')) { throw ('文件名不符合 Windows 保存规则: ' + $rel) }
            if ($seg -match '^(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$') { throw ('文件名不符合 Windows 保存规则: ' + $rel) }
        }
        return $true
    }
    function Expand-SftpTaskFiles([string]$taskDir, [string]$rel, $auth, [System.Collections.ArrayList]$out) {
        $taskDir = $taskDir.TrimEnd('/')
        if ($rel) { [void](Test-SafeRel $rel) }
        $remote = if ($rel) { $taskDir + '/' + $rel } else { $taskDir }
        $entries = @(Get-SftpEntries $remote $auth)
        if ($entries.Count -eq 1 -and $entries[0].single) {
            [void]$out.Add(@{ rel = $rel; size = $entries[0].size })
            return
        }
        foreach ($e in $entries) {
            $r2 = if ($rel) { $rel + '/' + $e.name } else { $e.name }
            if ($e.type -eq 'dir') { Expand-SftpTaskFiles $taskDir $r2 $auth $out }
            else {
                [void](Test-SafeRel $r2)
                if (-not (@($out | Where-Object { $_.rel -eq $r2 }).Count)) { [void]$out.Add(@{ rel = $r2; size = $e.size }) }
            }
        }
    }

    function Assert-Name {
        if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$') { throw ('非法任务名: ' + $Name) }
    }
    function Assert-NodeName([string]$n) {
        if (-not $n -or ($Nodes -notcontains $n)) { throw ('节点不在 allowedNodes: ' + $n) }
        if ($n -eq 'admin' -or $n -eq [string]$Srv.host) { throw '禁止在 admin 节点操作计算' }
    }
    function Assert-Node {
        if (-not $Node -or ($Nodes -notcontains $Node)) { throw ('节点不在 allowedNodes: ' + $Node) }
        if ($Node -eq 'admin' -or $Node -eq [string]$Srv.host) { throw '禁止在 admin 节点操作计算' }
    }
    function Quote-Bash([string]$s) { return "'" + ($s -replace "'", "'\''") + "'" }

    function Invoke-HfCli([string[]]$cliArgs, [string]$StdIn = '', [int]$TimeoutSec = 120) {
        $hf = Join-Path $RootDir 'hf.ps1'
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = 'powershell.exe'
        $psi.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $hf + '" ' + ($cliArgs -join ' ')
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.RedirectStandardInput = $true
        $psi.StandardOutputEncoding = $Utf8NoBom
        $psi.StandardErrorEncoding = $Utf8NoBom
        $psi.EnvironmentVariables['PATH'] = 'C:\Program Files\Git\cmd;' + $env:PATH
        $p = [System.Diagnostics.Process]::Start($psi)
        $oT = $p.StandardOutput.ReadToEndAsync()
        $eT = $p.StandardError.ReadToEndAsync()
        if ($StdIn) { $p.StandardInput.Write($StdIn) }
        $p.StandardInput.Close()
        $exited = $p.WaitForExit($TimeoutSec * 1000)
        if (-not $exited) { try { $p.Kill() } catch { } ; return @{ code = -9; out = ('CLI 超时（' + $TimeoutSec + ' s）'); timeout = $true } }
        try { $p.WaitForExit() } catch { }
        $out = $oT.Result + $eT.Result
        return @{ code = $p.ExitCode; out = $out }
    }

    # ---------- 远端只读脚本 ----------
    $remoteTaskPy = [IO.File]::ReadAllText((Join-Path $ScriptDir 'remote_task.py'), $Utf8NoBom)
    $workspaceFsPy = [IO.File]::ReadAllText((Join-Path (Split-Path -Parent $ScriptDir) 'workspace_fs.py'), $Utf8NoBom)
    $remoteWsPy = [IO.File]::ReadAllText((Join-Path $ScriptDir 'remote_workspace.py'), $Utf8NoBom)

    function Invoke-RemoteWs([string]$mode, [string]$payloadJson) {
        $pb64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($payloadJson))
        $py = $workspaceFsPy + "`n" + $remoteWsPy
        $b = @'
python3 - '{{MODE}}' '{{PB64}}' <<'PYEOF'
{{PY}}
PYEOF
'@
        $cmd = $b.Replace('{{MODE}}', $mode).Replace('{{PB64}}', $pb64).Replace('{{PY}}', $py)
        return (Invoke-HfSSH $cmd)
    }

    function Parse-WsBlock([string]$out) {
        $i = $out.IndexOf('@@WSBEGIN'); $j = $out.IndexOf('@@WEND')
        if ($i -lt 0 -or $j -lt $i) { return $null }
        $js = $out.Substring($i + 9, $j - $i - 9)
        try { return ($js | ConvertFrom-Json) } catch { return $null }
    }

    function Get-WsPayload {
        $raw = $env:HF_WS_PAYLOAD_B64
        if (-not $raw) { throw '缺少工作空间参数' }
        $txt = Decode-EnvB64 $raw
        if (-not $txt) { throw '工作空间参数解析失败' }
        try { return ($txt | ConvertFrom-Json) } catch { throw '工作空间参数 JSON 无效' }
    }

    function Invoke-WsGitFetch([int]$TimeoutMs = 15000) {
        $branch = [string]$Cfg.branch
        if (-not $branch -or $branch -match '[\s"\\]') { return $false }
        $spec = 'refs/heads/' + $branch + ':refs/remotes/origin/' + $branch
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = 'git'
        $psi.WorkingDirectory = [string]$Cfg.repoDir
        $psi.Arguments = 'fetch --quiet --no-recurse-submodules origin "' + $spec + '"'
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.EnvironmentVariables['GIT_TERMINAL_PROMPT'] = '0'
        $psi.EnvironmentVariables['GCM_INTERACTIVE'] = 'Never'
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $proc = $null
        try {
            $proc = [Diagnostics.Process]::Start($psi)
            # Drain both pipes concurrently. Never wait indefinitely for a helper to close them.
            $null = $proc.StandardError.ReadToEndAsync()
            $null = $proc.StandardOutput.ReadToEndAsync()
            if ($proc.WaitForExit($TimeoutMs)) { return ($proc.ExitCode -eq 0) }
            if (-not $proc.HasExited) {
                if ($env:OS -eq 'Windows_NT') {
                    # Windows PowerShell 5.1 lacks Kill(entireProcessTree).
                    $kill = New-Object Diagnostics.ProcessStartInfo
                    $kill.FileName = Join-Path $env:SystemRoot 'System32/taskkill.exe'
                    $kill.Arguments = '/T /F /PID ' + $proc.Id
                    $kill.UseShellExecute = $false
                    $kill.CreateNoWindow = $true
                    $kill.RedirectStandardOutput = $true
                    $kill.RedirectStandardError = $true
                    $stopper = [Diagnostics.Process]::Start($kill)
                    try { $null = $stopper.WaitForExit(2000) } finally { $stopper.Dispose() }
                } else { $proc.Kill($true) }
            }
            return $false
        } catch {
            return $false
        } finally {
            if ($proc) {
                try { if (-not $proc.HasExited) { $proc.Kill() } } catch { }
                $proc.Dispose()
            }
        }
    }
    function Get-WsRepoZips {
        $out = & git -C $Cfg.repoDir -c core.quotepath=false ls-tree -r -l ('origin/' + $Cfg.branch) '--' scripts 2>$null
        $list = @()
        foreach ($line in @($out)) {
            if ($line -notmatch '\.zip$') { continue }
            $parts = $line -split "`t", 2
            if ($parts.Count -lt 2) { continue }
            $meta = $parts[0] -split '\s+'
            $size = 0
            if ($meta.Count -ge 4) { [void][int64]::TryParse($meta[3], [ref]$size) }
            $list += @{ Path = $parts[1]; Size = $size }
        }
        return $list
    }
    function Resolve-WsPackageZip([string]$n) {
        $zips = Get-WsRepoZips
        foreach ($z in $zips) { if ([IO.Path]::GetFileNameWithoutExtension($z.Path) -ieq $n) { return $z } }
        foreach ($z in $zips) { if ((Split-Path -Leaf (Split-Path -Parent $z.Path)) -ieq $n) { return $z } }
        return $null
    }
    function Export-WsGitBlob([string]$repoRelPath, [string]$dest) {
        $spec = 'origin/' + $Cfg.branch + ':' + $repoRelPath
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = 'git'; $psi.Arguments = '-C "' + $Cfg.repoDir + '" show "' + $spec + '"'
        $psi.RedirectStandardOutput = $true; $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
        $p = [System.Diagnostics.Process]::Start($psi)
        $fs = [IO.File]::Create($dest)
        $p.StandardOutput.BaseStream.CopyTo($fs); $fs.Close(); $p.WaitForExit()
        return $p.ExitCode
    }
    function Test-WsZip([string]$path) {
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
        try {
            $z = [System.IO.Compression.ZipFile]::OpenRead($path); $n = $z.Entries.Count; $z.Dispose()
            return ($n -gt 0)
        } catch { return $false }
    }
    function Add-GpuGuard($payload, [string]$body) {
        if (@($payload.gpuIds).Count -eq 0) { return $body }
        $approved = (@($payload.approvedPids) | ForEach-Object { [int]$_ }) -join ' '
        $guard = @'
apps=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader,nounits) || { echo GPU_CHECK_FAILED; exit 1; }
for pid in $apps; do
  case " {{APPROVED}} " in
    *" $pid "*) ;;
    *) echo "GPU_BUSY PID=$pid 请重新检查显卡"; exit 1 ;;
  esac
done
'@
        $gpuEnv = [IO.File]::ReadAllText((Join-Path $ScriptDir 'gpu_env.sh'), $Utf8NoBom)
        return $gpuEnv + "`n" + $guard.Replace('{{APPROVED}}', $approved) + "`n" + $body
    }
    function Invoke-NodeBash([string]$node, [string]$bashBody, [int]$timeoutSec = 90) {
        $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($bashBody -replace "`r`n", "`n")))
        $inner = 'timeout ' + $timeoutSec + ' ssh -o BatchMode=yes -o ConnectTimeout=8 ' + $node + ' "echo ' + $b64 + ' | base64 -d | bash -s" 2>&1'
        return (Invoke-HfSSH $inner)
    }

    function Invoke-RemoteTask([string]$mode, [string]$dir, [int]$nl) {
        $b = @'
BASE='{{BASE}}'; NAME='{{NAME}}'; TDIR='{{TDIR}}'; MODE='{{MODE}}'; NL='{{NL}}'
D="$TDIR"
if [ -z "$D" ]; then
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
fi
if [ -z "$D" ]; then echo '@@PBEGIN{"ok":false,"dir":"","missing":true}@@PEND'; exit 0; fi
python3 - "$MODE" "$D" "$NAME" "$NL" <<'PYEOF'
{{PY}}
PYEOF
'@
        $cmd = $b.Replace('{{BASE}}', [string]$Srv.base).Replace('{{NAME}}', (Quote-Bash $Name)).Replace('{{TDIR}}', (Quote-Bash $dir)).Replace('{{MODE}}', $mode).Replace('{{NL}}', [string]$nl).Replace('{{PY}}', $remoteTaskPy)
        return (Invoke-HfSSH $cmd)
    }

    function Parse-PBlock([string]$out) {
        $i = $out.IndexOf('@@PBEGIN'); $j = $out.IndexOf('@@PEND')
        if ($i -lt 0 -or $j -lt $i) { return $null }
        $js = $out.Substring($i + 9, $j - $i - 9)
        try { return ($js | ConvertFrom-Json) } catch { return $null }
    }

    switch ($Action.ToLower()) {

        'probe' {
            # 只探测主机指纹与认证（不信任任何主机密钥）；需要 HF_LOGIN_PWD_B64 或已保存凭据
            try {
                $pwd = Get-AuthPassword
                if (-not $pwd) { throw '未提供密码' }
                $jfp = ''
                if ($JumpEnabled) {
                    $jpwd = Get-JumpPassword
                    if (-not $jpwd) { throw '缺少跳板机密码' }
                    $res = [HfSsh]::ProbeJump([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $pwd, $JumpHost, $JumpPort, $JumpUser, $jpwd)
                    $parts = $res.Split('|', 3)
                    if ($parts.Count -lt 3 -or $parts[0] -ne 'OK') { throw ('探测失败: ' + $res) }
                    $jfp = $parts[1]; $fp = $parts[2]
                } else {
                    $fp = [HfSsh]::Probe([string]$Srv.host, [int]$Srv.port, [string]$Srv.user, $pwd)
                }
                if (-not $fp) { throw '未能获取主机指纹' }
                Emit @{ ok = $true; data = @{ fingerprint = $fp; jumpFingerprint = $jfp } }
            } catch {
                Emit @{ ok = $false; error = $_.Exception.Message }
            }
        }

        'verify' {
            $r = Invoke-HfSSH 'hostname; whoami; date "+%F %T"'
            Emit @{ ok = ($r.Code -eq 0); data = @{ code = $r.Code; out = $r.Out.Trim() }; error = $(if ($r.Code -ne 0) { $r.Out.Trim() } else { $null }) }
        }

        'save_cred' {
            # 密码通过环境变量传入（HF_LOGIN_PWD_B64 / HF_JUMP_PWD_B64），经 DPAPI Export-Clixml 保存到当前 profile 目录
            if (-not (Test-Path $CredDir)) { New-Item -ItemType Directory -Path $CredDir -Force | Out-Null }
            $saved = @()
            if ($env:HF_LOGIN_PWD_B64) {
                $pwd = Decode-EnvB64 $env:HF_LOGIN_PWD_B64
                if (-not $pwd) { throw '密码为空' }
                $sec = ConvertTo-SecureString -String $pwd -AsPlainText -Force
                $cred = New-Object System.Management.Automation.PSCredential([string]$Srv.user, $sec)
                & icacls $CredDir /inheritance:r /grant:r ($env:USERNAME + ':(OI)(CI)F') 2>$null | Out-Null
                $cred | Export-Clixml -Path $CredFile -Force
                & icacls $CredFile /inheritance:r /grant:r ($env:USERNAME + ':F') 2>$null | Out-Null
                $saved += 'cred'
            }
            if ($env:HF_JUMP_PWD_B64) {
                $jpwd = Decode-EnvB64 $env:HF_JUMP_PWD_B64
                if (-not $jpwd) { throw '跳板机密码为空' }
                $jsec = ConvertTo-SecureString -String $jpwd -AsPlainText -Force
                $jcred = New-Object System.Management.Automation.PSCredential([string]$JumpUser, $jsec)
                $jcred | Export-Clixml -Path $JumpCredFile -Force
                & icacls $JumpCredFile /inheritance:r /grant:r ($env:USERNAME + ':F') 2>$null | Out-Null
                $saved += 'jump_cred'
            }
            if ($saved.Count -eq 0) { throw '未通过环境变量提供密码' }
            Emit @{ ok = $true; data = @{ saved = $saved; credDir = $CredDir } }
        }

        'clear_cred' {
            if (Test-Path $CredFile) { Remove-Item -Force $CredFile }
            if (Test-Path $JumpCredFile) { Remove-Item -Force $JumpCredFile }
            Emit @{ ok = $true; data = @{ cleared = $true } }
        }

        'info' {
            $cred = Get-SavedCredential
            $fp = Get-TrustedFp
            $tasks = @(Get-Tasks)
            $fpMask = ''
            if ($fp) { $fpMask = if ($fp.Length -gt 16) { $fp.Substring(0, 16) + '…' } else { $fp } }
            Emit @{ ok = $true; data = @{
                version = '1.0.0'
                auth = @{ loggedIn = [bool]$cred; hasFingerprint = [bool]$fp; fingerprintMasked = $fpMask; user = [string]$Srv.user; host = [string]$Srv.host; port = [int]$Srv.port }
                config = @{ allowedNodes = @($Nodes); repo = [string]$Cfg.repo; branch = [string]$Cfg.branch; pkgDirName = (Split-Path -Leaf ([string]$Cfg.pkgDir)); resultDirName = (Split-Path -Leaf ([string]$Cfg.resultDir)); base = [string]$Srv.base }
                tasks = $tasks
                taskCount = $tasks.Count
            } }
        }

        'ssh_test' {
            $r = Invoke-HfSSH 'hostname; whoami; date "+%F %T"'
            Emit @{ ok = ($r.Code -eq 0); data = @{ code = $r.Code; out = $r.Out.Trim() }; error = $(if ($r.Code -ne 0) { $r.Out.Trim() } else { $null }) }
        }

        'monitor' {
            $mode = if ($Name -eq 'ssh') { 'ssh' } else { 'auto' }
            $allowed = @($Nodes | Where-Object { $_ -match '^[a-zA-Z0-9][a-zA-Z0-9._-]*$' -and $_ -ne 'admin' -and $_ -ne $Srv.host })
            $tpl = [IO.File]::ReadAllText((Join-Path $ScriptDir 'monitor.sh'), $Utf8NoBom)
            $r = Invoke-HfSSH ($tpl.Replace('{{MODE}}', $mode).Replace('{{NODES}}', ($allowed -join ' ')))
            if ($r.Code -ne 0) { throw '无法读取集群监控快照，请检查 SSH 连接' }
            Emit @{ ok = $true; data = @{ raw = $r.Out } }
        }

        'nodes' {
            if ($Node) {
                Assert-Node
                $nl = $Node
            } else {
                $nl = ($Nodes -join ' ')
            }
            $tpl = @'
NODES="{{NODES}}"
T=$(mktemp -d) || exit 1; i=0
for n in $NODES; do
  i=$((i+1)); f=$(printf "%s/%02d" "$T" $i)
  (
  echo "###NODE $n"
  timeout 22 ssh -o BatchMode=yes -o ConnectTimeout=8 "$n" 'bash -s' <<'ZZEOF' 2>/dev/null
H=$(hostname 2>/dev/null)
MD=$(grep -m1 -i 'model name' /proc/cpuinfo 2>/dev/null | awk -F: '{gsub(/^ +/,"",$2); print $2}')
PH=$(lscpu -p=Core,Socket 2>/dev/null | grep -v '^#' | sort -u | wc -l | tr -d ' ')
[ "$PH" = "0" -o -z "$PH" ] && PH=0
LO=$(lscpu 2>/dev/null | awk -F: '/^CPU\(s\)/{gsub(/ /,"",$2); print $2; exit}')
VI=$(env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc 2>/dev/null)
LD=$(awk '{print $1" "$2" "$3}' /proc/loadavg 2>/dev/null)
MT=$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null)
MA=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo 2>/dev/null)
UP=$(awk '{print int($1)}' /proc/uptime 2>/dev/null)
echo "HOST=$H"; echo "MODEL=$MD"; echo "PHYS=$PH"; echo "LOG=$LO"; echo "VIS=$VI"; echo "LOAD=$LD"; echo "MEMT_KB=$MT"; echo "MEMA_KB=$MA"; echo "UPTIME_S=$UP"; echo "DATE=$(date '+%Y-%m-%d %H:%M:%S')"
nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits 2>/dev/null | while IFS= read -r l; do echo "GPU=$l"; done
nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader,nounits 2>/dev/null | while IFS= read -r l; do echo "GPUAPP=$l"; done
echo "SAMPLE_TS=$(date +%s)"
echo "PSBEGIN"
ps -eo pid,comm,etimes,pcpu,pmem,rss,args --no-headers 2>/dev/null | awk '$4+0 >= 5.0 || $2 ~ /^(vasp_std|vasp_gam|vasp_ncl|vasp|gpumd|nep)$/ || $0 ~ /[a]tomflow-worker|[s]tart\.sh/ || $7 ~ /collect\.py/ || $7 ~ /check\.py/ {print}'
echo "PSEND"
PIDS=$(ps -eo pid,comm,args --no-headers 2>/dev/null | awk '$2 ~ /^(vasp_std|vasp_gam|vasp_ncl|vasp|gpumd|nep)$/ || $0 ~ /[a]tomflow-worker|[s]tart\.sh/ {print $1}' | sort -u)
echo "CWDBEGIN"
for p in $PIDS; do echo "CWD=$p|$(readlink /proc/$p/cwd 2>/dev/null)"; done
echo "CWDEND"
echo "STBEGIN"
for p in $PIDS; do st=$(awk '{print $22}' /proc/$p/stat 2>/dev/null); [ -n "$st" ] && echo "ST=$p|$st"; done
echo "STEND"
echo "STAT_OK"
ZZEOF
  echo "###ENDNODE $n"
  ) > "$f" 2>&1 &
done
wait
if [ "{{FULL}}" = yes ]; then
echo "###DISK"
df -B1 "{{BASE}}" /home 2>/dev/null | awk 'NR>1{print "DISK="$6"|"$2"|"$3"|"$4"|"$5}'
echo "###ADMIN"
hostname
date '+%F %T'
fi
cat "$T"/* 2>/dev/null
rm -rf "$T"
'@
            if ($Node) {
                # Keep the same CPU/GPU/process accounting, skip shared disk checks.
                $tpl = $tpl.Replace('{{FULL}}', 'no').Replace('timeout 22 ssh', 'timeout 10 ssh').Replace('ConnectTimeout=8', 'ConnectTimeout=4')
            } else {
                $tpl = $tpl.Replace('{{FULL}}', 'yes')
            }
            $cmd = $tpl.Replace('{{NODES}}', $nl).Replace('{{BASE}}', [string]$Srv.base)
            $r = Invoke-HfSSH $cmd
            Emit @{ ok = ($r.Code -eq 0); data = @{ code = $r.Code; raw = $r.Out }; error = $(if ($r.Code -ne 0) { $r.Out.Trim() } else { $null }) }
        }

        'node_top' {
            Assert-Node
            $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("top -b -n 1 -o %CPU | head -45`n"))
            $inner = 'ssh -o BatchMode=yes -o ConnectTimeout=8 ' + $Node + ' "echo ' + $b64 + ' | base64 -d | bash -s"'
            $r = Invoke-HfSSH $inner
            Emit @{ ok = ($r.Code -eq 0); data = @{ node = $Node; out = $r.Out }; error = $(if ($r.Code -ne 0) { $r.Out.Trim() } else { $null }) }
        }

        'task_probe' {
            Assert-Name
            if ($env:HF_TASK_DIR) { $dir = [string]$env:HF_TASK_DIR } else {
                $t = @(Get-Tasks | Where-Object { $_.name -eq $Name }) | Select-Object -Last 1
                $dir = if ($t -and $t.dir) { [string]$t.dir } else { '' }
            }
            $r = Invoke-RemoteTask 'probe' $dir 0
            Emit @{ ok = ($r.Code -eq 0); data = @{ code = $r.Code; raw = $r.Out }; error = $(if ($r.Code -ne 0) { $r.Out.Trim() } else { $null }) }
        }

        'task_curves' {
            Assert-Name
            if ($env:HF_TASK_DIR) { $dir = [string]$env:HF_TASK_DIR } else {
                $t = @(Get-Tasks | Where-Object { $_.name -eq $Name }) | Select-Object -Last 1
                $dir = if ($t -and $t.dir) { [string]$t.dir } else { '' }
            }
            $n = [Math]::Max(50, [Math]::Min(20000, $Lines))
            $r = Invoke-RemoteTask 'series' $dir $n
            Emit @{ ok = ($r.Code -eq 0); data = @{ code = $r.Code; raw = $r.Out }; error = $(if ($r.Code -ne 0) { $r.Out.Trim() } else { $null }) }
        }

        'task_log' {
            Assert-Name
            if ($env:HF_TASK_DIR) { $dir = [string]$env:HF_TASK_DIR } else {
                $t = @(Get-Tasks | Where-Object { $_.name -eq $Name }) | Select-Object -Last 1
                $dir = if ($t -and $t.dir) { [string]$t.dir } else { '' }
            }
            $n = [Math]::Max(20, [Math]::Min(4000, $Lines))
            $r = Invoke-RemoteTask 'log' $dir $n
            Emit @{ ok = ($r.Code -eq 0); data = @{ code = $r.Code; raw = $r.Out }; error = $(if ($r.Code -ne 0) { $r.Out.Trim() } else { $null }) }
        }

        'packages' {
            $branch = [string]$Cfg.branch
            $repoDir = [string]$Cfg.repoDir
            $hasGit = [bool](Get-Command git -ErrorAction SilentlyContinue)
            $gitCan = $hasGit -and $repoDir -and (Test-Path $repoDir) -and [string]$Cfg.repo
            $fetchOut = ''; $fetchOk = $false; $commit = ''; $date = ''; $tree = @()
            if ($gitCan) {
                $fetchOk = Invoke-WsGitFetch
                if (-not $fetchOk) { $fetchOut = 'Git 同步失败或超时（限时 15 秒），仅显示本地缓存，可能不是最新版。' }
                $cached = & git -C $repoDir rev-parse --verify --quiet ('origin/' + $branch + '^{commit}')
                if ($LASTEXITCODE -ne 0 -or -not $cached) {
                    $fetchOut = 'Git 同步失败，未找到该分支的本地缓存，请检查网络和仓库配置。'
                } else {
                    $commit = (& git -C $repoDir rev-parse ('origin/' + $branch) 2>$null | Out-String).Trim()
                    $date = (& git -C $repoDir log -1 '--format=%ci' ('origin/' + $branch) 2>$null | Out-String).Trim()
                    $tree = & git -C $repoDir -c core.quotepath=false ls-tree -r -l ('origin/' + $branch) '--' scripts 2>$null
                }
            } else {
                $fetchOut = 'GitHub 为可选项：当前未配置仓库/分支或未安装 Git。标准计算包不可用，但本地上传、模板和 SFTP 结果下载不需要 Git。'
            }
            $pkgs = @()
            foreach ($line in @($tree)) {
                if ($line -notmatch '\.zip$') { continue }
                $p = $line -split "`t", 2
                if ($p.Count -lt 2) { continue }
                $meta = $p[0] -split '\s+'
                $size = 0; if ($meta.Count -ge 4) { [void][int64]::TryParse($meta[3], [ref]$size) }
                $pkgs += @{ name = [IO.Path]::GetFileNameWithoutExtension($p[1]); path = $p[1]; size = $size }
            }
            $localPkgs = @()
            if ($Cfg.pkgDir -and (Test-Path ([string]$Cfg.pkgDir))) {
                foreach ($f in @(Get-ChildItem -Path ([string]$Cfg.pkgDir) -File -Filter '*.zip' -ErrorAction SilentlyContinue)) {
                    $localPkgs += @{ name = $f.BaseName; file = $f.Name; size = $f.Length; mtime = $f.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') }
                }
            }
            $remoteRaw = ''
            try {
                $rb = @'
echo '[runs]'; ls -1t '{{BASE}}/{{RUNS}}' 2>/dev/null | head -30
echo '[incoming]'; ls -1t '{{BASE}}/{{INC}}' 2>/dev/null | head -30
'@
                $rc = $rb.Replace('{{BASE}}', [string]$Srv.base).Replace('{{RUNS}}', [string]$Srv.runs).Replace('{{INC}}', [string]$Srv.incoming)
                $rr = Invoke-HfSSH $rc
                if ($rr.Code -eq 0) { $remoteRaw = $rr.Out }
            } catch { }
            Emit @{ ok = $true; data = @{ fetchOk = $fetchOk; fetchMsg = $fetchOut.Trim(); branch = $branch; commit = $commit; date = $date; pkgs = $pkgs; localPkgs = $localPkgs; remoteRaw = $remoteRaw } }
        }

        'results' {
            $root = [string]$Cfg.resultDir
            $list = @()
            if (Test-Path $root) {
                foreach ($d in @(Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue)) {
                    foreach ($s in @(Get-ChildItem -Path $d.FullName -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)) {
                        $tars = @(Get-ChildItem -Path $s.FullName -File -Filter '*.tar.gz' -ErrorAction SilentlyContinue)
                        $meta = $null
                        $mj = Join-Path $s.FullName 'metadata.json'
                        if (Test-Path $mj) { try { $meta = Get-Content -Raw -Encoding UTF8 $mj | ConvertFrom-Json } catch { } }
                        $list += @{
                            package = $d.Name; stamp = $s.Name; path = $s.FullName
                            tars = @($tars | ForEach-Object { @{ name = $_.Name; size = $_.Length; mtime = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss') } })
                            metadata = $meta
                        }
                    }
                }
            }
            Emit @{ ok = $true; data = @{ rootName = (Split-Path -Leaf $root); items = $list; count = $list.Count } }
        }

        'history' {
            $tasks = @(Get-Tasks)
            $root = [string]$Cfg.resultDir
            $resMap = @{}
            if (Test-Path $root) {
                foreach ($d in @(Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue)) {
                    $m = @(Get-ChildItem -Path $d.FullName -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
                    if ($m.Count -gt 0) { $resMap[$d.Name] = @{ latest = $m[0].Name; count = $m.Count } }
                }
            }
            $logTail = ''
            $lf = @(Get-ChildItem -Path (Join-Path $RootDir 'logs') -File -Filter 'hf_*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending) | Select-Object -First 1
            if ($lf) { try { $logTail = (Get-Content -Path $lf.FullName -Tail 80 -Encoding UTF8) -join "`n" } catch { } }
            Emit @{ ok = $true; data = @{ tasks = $tasks; results = $resMap; logTail = $logTail } }
        }

        'fetch' {
            Assert-Name
            $a = @('fetch', $Name); if ($Offline) { $a += '-Offline' }
            $r = Invoke-HfCli $a '' 900
            Emit @{ ok = ($r.code -eq 0); data = @{ code = $r.code; out = $r.out }; error = $(if ($r.code -ne 0) { $r.out.Trim() } else { $null }) }
        }

        'sync' {
            $r = Invoke-HfCli @('sync') '' 900
            Emit @{ ok = ($r.code -eq 0); data = @{ code = $r.code; out = $r.out }; error = $(if ($r.code -ne 0) { $r.out.Trim() } else { $null }) }
        }

        'submit' {
            Assert-Name
            Assert-Node
            $r = Invoke-HfCli @('start', $Name, $Node) ("y`n") 300
            Emit @{ ok = ($r.code -eq 0); data = @{ code = $r.code; out = $r.out }; error = $(if ($r.code -ne 0) { $r.out.Trim() } else { $null }) }
        }

        'files_python' {
            Assert-Node
            $p = Get-WsPayload
            $result = Invoke-NodeBash $Node ([string]$p.script) 35
            if ($result.Code -ne 0) { throw ('计算节点执行失败，请检查目录、脚本权限、python3 和日志：' + $result.Out) }
            Emit @{ ok = $true; data = @{ output = [string]$result.Out } }
        }

        'files_put' {
            $p = Get-WsPayload
            $target = [string]$p.remote
            if (-not $target -or -not $target.StartsWith('/') -or $target.EndsWith('/') -or
                $target -match '(^|/)\.\.(/|$)' -or $target -match '[\\\x00-\x1f]') { throw '目标路径不合法' }
            Send-FileToServer ([string]$p.local) $target $false
            Emit @{ ok = $true; data = @{ ok = $true } }
        }

        'files_browse' {
            $auth = Get-SftpAuth
            [HfSsh]::BrowsePipe = $true
            $null = Get-SftpLines '/' $auth
        }

        'ws_list' {
            $p = Get-WsPayload
            $taskDir = [string]$p.taskDir
            if (-not $taskDir -or -not $taskDir.StartsWith('/') -or $taskDir -match '(^|/)\.\.(/|$)') { throw '任务目录不合法' }
            $rel = [string]$p.relPath
            if ($rel) { [void](Test-SafeRel $rel) }
            $auth = Get-SftpAuth
            $remote = $taskDir.TrimEnd('/')
            if (-not $remote -and -not $rel) { $remote = '/' }
            if ($rel) { $remote = $remote + '/' + $rel }
            $entries = @(Get-SftpEntries $remote $auth)
            $singleFile = $false
            $idx = $remote.LastIndexOf('/')
            $baseName = if ($idx -ge 0) { $remote.Substring($idx + 1) } else { $remote }
            if ($rel -and $entries.Count -eq 1 -and $entries[0].single -and $entries[0].name -eq $baseName) { $singleFile = $true }
            Emit @{ ok = $true; data = @{ ok = $true; taskDir = $taskDir; relPath = $rel; isFile = $singleFile; entries = $entries; count = $entries.Count } }
        }

        'ws_download' {
            $p = Get-WsPayload
            $taskDir = [string]$p.taskDir
            if (-not $taskDir -or -not $taskDir.StartsWith('/') -or $taskDir -match '(^|/)\.\.(/|$)') { throw '任务目录不合法' }
            $destDir = [string]$p.destDir
            if (-not $destDir -or -not [IO.Path]::IsPathRooted($destDir)) { throw '本地目标目录不合法' }
            $destFull = [IO.Path]::GetFullPath($destDir)
            $auth = Get-SftpAuth
            $flat = New-Object System.Collections.ArrayList
            foreach ($f in @($p.files)) {
                $r = [string]$f
                if (-not $r) { continue }
                [void](Test-SafeRel $r)
                Expand-SftpTaskFiles $taskDir $r $auth $flat
            }
            $done = @(); $total = 0
            foreach ($f in @($flat)) {
                $rel = [string]$f.rel
                [void](Test-SafeRel $rel)
                $local = [IO.Path]::GetFullPath((Join-Path $destFull ($rel -replace '/', [IO.Path]::DirectorySeparatorChar)))
                if (-not $local.StartsWith($destFull.TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar)) { throw ('本地目标越界: ' + $rel) }
                $remote = $taskDir.TrimEnd('/') + '/' + $rel
                Save-SftpFile $remote $local $auth
                $sz = 0; try { $sz = (Get-Item -LiteralPath $local).Length } catch { }
                $total += $sz
                $done += @{ path = $rel; size = $sz }
            }
            Emit @{ ok = $true; data = @{ ok = $true; files = $done; totalSize = $total; destDir = $destFull } }
        }

        'ws_submit_custom' {
            $p = Get-WsPayload
            $pkg = [string]$p.name
            $node = [string]$p.node
            if ($pkg -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$') { throw '非法任务名' }
            Assert-NodeName $node
            $ws = $p.workspace
            if (-not $ws -or -not $ws.remoteDir -or -not $ws.uuid) { throw '缺少个人工作空间配置' }
            $personalDir = [string]$ws.remoteDir
            $ownerUuid = [string]$ws.uuid
            $identifier = [string]$ws.identifier
            $nickname = [string]$ws.nickname
            $command = [string]$p.command
            if (-not $command -or $command.Length -gt 2000 -or $command -match "[`r`n`0]") { throw '运行命令不合法' }
            $localZip = [string]$p.localZipPath
            if (-not $localZip -or -not (Test-Path -LiteralPath $localZip)) { throw '本地上传包不存在' }
            $gpuIds = @(); if ($null -ne $p.gpuIds) { $gpuIds = @($p.gpuIds) }
            $cpuCores = 0; try { $cpuCores = [int]$p.cpuCores } catch { }
            $remoteTaskDir = ''; $taskUuid = ''; $specJson = ($p.spec | ConvertTo-Json -Depth 10 -Compress)
            try {
                $taskUuid = [guid]::NewGuid().ToString('N')
                $ts = Get-Date -Format 'yyyyMMdd_HHmmss'
                $safeName = ($pkg -replace '[^A-Za-z0-9_.-]', '_')
                $dirName = $safeName + '_' + $ts + '_' + $taskUuid.Substring(0, 8)
                $prep = @{ mode = 'prepare_submit'; personalDir = $personalDir; ownerUuid = $ownerUuid; identifier = $identifier;
                           nickname = $nickname; name = $pkg; package = $pkg; program = [string]$p.spec.program; node = $node;
                           taskUuid = $taskUuid; dirName = $dirName; cpuCores = $cpuCores; gpuIds = $gpuIds; startArg = '';
                           spec = $p.spec; command = $command; taskSource = 'custom' }
                $pr = Parse-WsBlock ([string](Invoke-RemoteWs 'prepare_submit' ($prep | ConvertTo-Json -Compress -Depth 10)).Out)
                if (-not $pr -or -not $pr.ok) { throw ('创建任务目录失败: ' + $(if ($pr) { [string]$pr.error } else { '无输出' })) }
                $remoteTaskDir = [string]$pr.taskDir
                $rzip = $remoteTaskDir + '/.atomflow_pkg.zip'
                Send-FileToServer $localZip $rzip
                $ep = @{ mode = 'extract_package'; personalDir = $personalDir; ownerUuid = $ownerUuid; taskDir = $remoteTaskDir }
                $er = Parse-WsBlock ([string](Invoke-RemoteWs 'extract_package' ($ep | ConvertTo-Json -Compress -Depth 6)).Out)
                if (-not $er -or -not $er.ok) { throw ('解压计算包失败: ' + $(if ($er) { [string]$er.error } else { '无输出' })) }
                # 用户已确认运行命令：仅在此时、仅在目标节点执行（不执行任何未确认的预检查脚本）
                $b64cmd = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($command))
                $tpl = [IO.File]::ReadAllText((Join-Path $ScriptDir 'worker.sh'), $Utf8NoBom)
                $body = $tpl.Replace('{{DIR}}', (Quote-Bash $remoteTaskDir)).Replace('{{B64}}', $b64cmd)
                $lr = Invoke-NodeBash $node (Add-GpuGuard $p $body) 60
                $lout = [string]$lr.Out
                $pidv = ''
                if ($lr.Code -ne 0 -or $lout -notmatch '(?m)^(?:Started )?PID[=\s]+(\d+)\b') {
                    throw ('未确认启动 PID，请先检查任务目录，勿重复提交。' + $lout)
                }
                $pidv = $Matches[1]
                $st = ''; $cwd = ''
                if ($pidv) {
                    $chkBody = "p=" + $pidv + "`nst=`$(awk '{print `$22}' /proc/`$p/stat 2>/dev/null)`ncw=`$(readlink /proc/`$p/cwd 2>/dev/null)`necho ST=`$st`necho CWD=`$cw"
                    $cr = Invoke-NodeBash $node $chkBody 30
                    $ct = [string]$cr.Out
                    if ($ct -match 'ST=(\d+)') { $st = $Matches[1] }
                    if ($ct -match 'CWD=([^\r\n]+)') { $cwd = $Matches[1].Trim() }
                }
                $fp = @{ mode = 'finalize_submit'; personalDir = $personalDir; ownerUuid = $ownerUuid; taskDir = $remoteTaskDir;
                          pid = $pidv; processStartTime = $st; cwd = $cwd; status = $(if ($pidv) { 'running' } else { 'submitted' }) }
                $fr = Parse-WsBlock ([string](Invoke-RemoteWs 'finalize_submit' ($fp | ConvertTo-Json -Compress -Depth 6)).Out)
                if (-not $fr -or -not $fr.ok) { throw ('写入任务元数据失败: ' + $(if ($fr) { [string]$fr.error } else { '无输出' })) }
                Emit @{ ok = $true; data = @{ ok = $true; taskUuid = $taskUuid; taskDir = $remoteTaskDir; pid = $pidv;
                    processStartTime = $st; cwd = $cwd; out = $lout; command = $command; meta = $fr.meta } }
            } catch {
                $lastErr = $_.Exception.Message
                if ($remoteTaskDir -and $ownerUuid) {
                    try {
                        $fp2 = @{ mode = 'finalize_submit'; personalDir = $personalDir; ownerUuid = $ownerUuid; taskDir = $remoteTaskDir;
                                  pid = ''; processStartTime = ''; cwd = ''; status = 'submit_failed' }
                        [void](Invoke-RemoteWs 'finalize_submit' ($fp2 | ConvertTo-Json -Compress -Depth 6))
                    } catch { }
                }
                Emit @{ ok = $false; error = $lastErr }
            }
        }

        'ws' {
            $p = Get-WsPayload
            $mode = [string]$p.mode
            if (@('home','browse','init','list_tasks') -notcontains $mode) { throw ('不支持的工作空间动作: ' + $mode) }
            $json = $p | ConvertTo-Json -Compress -Depth 8
            $r = Invoke-RemoteWs $mode $json
            $pb = Parse-WsBlock ([string]$r.Out)
            if (-not $pb) {
                $txt = ([string]$r.Out).Trim()
                if ($txt.Length -gt 300) { $txt = $txt.Substring(0, 300) }
                Emit @{ ok = $false; error = ('工作空间远端操作失败: ' + $txt) }
            } elseif ($pb.ok -eq $false) {
                Emit @{ ok = $false; error = [string]$pb.error }
            } else {
                Emit @{ ok = $true; data = $pb }
            }
        }

        'ws_submit' {
            # 在个人工作空间创建任务目录、写入 .atomflow-task.json、上传并启动计算包
            $p = Get-WsPayload
            $pkg = [string]$p.name
            $node = [string]$p.node
            if ($pkg -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$') { throw '非法任务名' }
            Assert-NodeName $node
            $ws = $p.workspace
            if (-not $ws -or -not $ws.remoteDir -or -not $ws.uuid) { throw '缺少个人工作空间配置' }
            $personalDir = [string]$ws.remoteDir
            $ownerUuid = [string]$ws.uuid
            $identifier = [string]$ws.identifier
            $nickname = [string]$ws.nickname
            $startArg = if ($p.startArg) { [string]$p.startArg } else { 'full' }
            $preArg = if ($p.preArg) { [string]$p.preArg } else { '' }
            if ($preArg -and $preArg -notmatch '^[A-Za-z0-9_-]{1,32}$') { throw '预检查参数不合法' }
            if ($startArg -notmatch '^[A-Za-z0-9_-]{1,32}$') { throw '启动参数不合法' }
            $gpuIds = @()
            if ($null -ne $p.gpuIds) { $gpuIds = @($p.gpuIds) }
            $cpuCores = 0
            try { $cpuCores = [int]$p.cpuCores } catch { $cpuCores = 0 }

            $lastErr = ''
            $remoteTaskDir = ''
            $taskUuid = ''
            try {
                $fetchOk = Invoke-WsGitFetch
                if (-not $fetchOk) {
                    Write-WebLog 'ws_submit: git fetch 失败或超时，尝试使用本地缓存'
                    $cached = & git -C $Cfg.repoDir rev-parse --verify --quiet ('origin/' + $Cfg.branch + '^{commit}')
                    if ($LASTEXITCODE -ne 0 -or -not $cached) { throw 'Git 同步失败且分支无本地缓存，未上传计算包' }
                }
                $z = Resolve-WsPackageZip $pkg
                if (-not $z -and -not $fetchOk) { throw ('Git 同步失败，缓存中找不到计算包，未上传：' + $pkg) }
                if (-not $z) { throw ('GitHub scripts/ 下没有该计算包: ' + $pkg) }
                $tmpZip = Join-Path ([IO.Path]::GetTempPath()) ('atomflow_ws_' + [guid]::NewGuid().ToString('N') + '.zip')
                if ((Export-WsGitBlob $z.Path $tmpZip) -ne 0) { throw '计算包导出失败' }
                if (-not (Test-WsZip $tmpZip)) { throw '计算包 zip 校验失败' }
                $taskUuid = [guid]::NewGuid().ToString('N')
                $ts = Get-Date -Format 'yyyyMMdd_HHmmss'
                $safeName = ($pkg -replace '[^A-Za-z0-9_.-]', '_')
                $dirName = $safeName + '_' + $ts + '_' + $taskUuid.Substring(0, 8)
                $prep = @{ mode = 'prepare_submit'; personalDir = $personalDir; ownerUuid = $ownerUuid; identifier = $identifier;
                           nickname = $nickname; name = $pkg; package = $pkg; program = $pkg; node = $node;
                           taskUuid = $taskUuid; dirName = $dirName; cpuCores = $cpuCores; gpuIds = $gpuIds; startArg = $startArg }
                $pr = Parse-WsBlock ([string](Invoke-RemoteWs 'prepare_submit' ($prep | ConvertTo-Json -Compress -Depth 6)).Out)
                if (-not $pr -or -not $pr.ok) { throw ('创建任务目录失败: ' + $(if ($pr) { [string]$pr.error } else { '无输出' })) }
                $remoteTaskDir = [string]$pr.taskDir
                $rzip = $remoteTaskDir + '/.atomflow_pkg.zip'
                try { Send-FileToServer $tmpZip $rzip }
                finally { Remove-Item -LiteralPath $tmpZip -Force -ErrorAction SilentlyContinue }
                $ep = @{ mode = 'extract_package'; personalDir = $personalDir; ownerUuid = $ownerUuid; taskDir = $remoteTaskDir }
                $er = Parse-WsBlock ([string](Invoke-RemoteWs 'extract_package' ($ep | ConvertTo-Json -Compress -Depth 6)).Out)
                if (-not $er -or -not $er.ok) { throw ('解压计算包失败: ' + $(if ($er) { [string]$er.error } else { '无输出' })) }
                $launch = 'cd ' + (Quote-Bash $remoteTaskDir) + ' && bash start.sh ' + $startArg
                if ($pkg -eq 'Hf_check') {
                    $cmd64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('bash run.sh quick'))
                    $tpl = [IO.File]::ReadAllText((Join-Path $ScriptDir 'worker.sh'), $Utf8NoBom)
                    $launch = $tpl.Replace('{{DIR}}', (Quote-Bash $remoteTaskDir)).Replace('{{B64}}', $cmd64)
                }
                $lr = Invoke-NodeBash $node (Add-GpuGuard $p $launch) 120
                $lout = [string]$lr.Out
                $pidv = ''
                if ($lr.Code -ne 0 -or $lout -notmatch '(?m)^(?:Started )?PID[=\s]+(\d+)\b') {
                    throw ('未确认启动 PID，请先检查任务目录，勿重复提交。' + $lout)
                }
                $pidv = $Matches[1]
                $st = ''; $cwd = ''
                if ($pidv) {
                    $chkBody = "p=" + $pidv + "`nst=`$(awk '{print `$22}' /proc/`$p/stat 2>/dev/null)`ncw=`$(readlink /proc/`$p/cwd 2>/dev/null)`necho ST=`$st`necho CWD=`$cw"
                    $cr = Invoke-NodeBash $node $chkBody 30
                    $ct = [string]$cr.Out
                    if ($ct -match 'ST=(\d+)') { $st = $Matches[1] }
                    if ($ct -match 'CWD=([^\r\n]+)') { $cwd = $Matches[1].Trim() }
                }
                $fp = @{ mode = 'finalize_submit'; personalDir = $personalDir; ownerUuid = $ownerUuid; taskDir = $remoteTaskDir;
                          pid = $pidv; processStartTime = $st; cwd = $cwd; status = $(if ($pidv) { 'running' } else { 'submitted' }) }
                $fr = Parse-WsBlock ([string](Invoke-RemoteWs 'finalize_submit' ($fp | ConvertTo-Json -Compress -Depth 6)).Out)
                if (-not $fr -or -not $fr.ok) { throw ('写入任务元数据失败: ' + $(if ($fr) { [string]$fr.error } else { '无输出' })) }
                if (-not $fetchOk) { $lout = "Git 同步失败或超时，已使用本地缓存提交（$cached）。" + [Environment]::NewLine + $lout }
                Emit @{ ok = $true; data = @{ ok = $true; taskUuid = $taskUuid; taskDir = $remoteTaskDir; pid = $pidv;
                    processStartTime = $st; cwd = $cwd; launched = [bool]$pidv; out = $lout; meta = $fr.meta } }
            } catch {
                $lastErr = $_.Exception.Message
                if ($remoteTaskDir -and $ownerUuid) {
                    try {
                        $fp2 = @{ mode = 'finalize_submit'; personalDir = $personalDir; ownerUuid = $ownerUuid; taskDir = $remoteTaskDir;
                                  pid = ''; processStartTime = ''; cwd = ''; status = 'submit_failed' }
                        [void](Invoke-RemoteWs 'finalize_submit' ($fp2 | ConvertTo-Json -Compress -Depth 6))
                    } catch { }
                }
                Emit @{ ok = $false; error = $lastErr }
            }
        }

        'gpu_check' {
            Assert-Node
            $gpuScript = @'
out=$(nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits 2>&1); rc=$?
if [ $rc -ne 0 ]; then echo "NVFAIL=$(printf '%s' "$out" | tr '\n' ' ' | cut -c1-300)"; exit 0; fi
echo "HOST=$(hostname 2>/dev/null)"; echo "NODE={{NODE}}"
printf '%s\n' "$out" | while IFS= read -r l; do [ -n "$l" ] && echo "GPU=$l"; done
apps=$(nvidia-smi --query-compute-apps=pid,process_name,used_gpu_memory --format=csv,noheader,nounits 2>&1); rc2=$?
if [ $rc2 -ne 0 ]; then echo "APPFAIL=$(printf '%s' "$apps" | tr '\n' ' ' | cut -c1-300)"; exit 0; fi
printf '%s\n' "$apps" | while IFS= read -r l; do [ -n "$l" ] && echo "APP=$l"; done
for p in $(nvidia-smi --query-compute-apps=pid --format=csv,noheader,nounits 2>/dev/null | tr -d ' '); do
  line=$(ps -o pid=,user=,comm=,args= -p "$p" --no-headers 2>/dev/null | head -1 | sed 's/^ *//')
  [ -n "$line" ] && echo "PROC=$line"
done
exit 0
'@
            $gs = $gpuScript.Replace('{{NODE}}', $Node)
            $gb64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($gs -replace "`r`n", "`n")))
            $inner = 'timeout 30 ssh -o BatchMode=yes -o ConnectTimeout=8 ' + $Node + ' "echo ' + $gb64 + ' | base64 -d | bash -s" 2>&1'
            $r = Invoke-HfSSH $inner
            Emit @{ ok = ($r.Code -eq 0); data = @{ node = $Node; code = $r.Code; raw = $r.Out }; error = $(if ($r.Code -ne 0) { $r.Out.Trim() } else { $null }) }
        }

        default { throw ('未知动作: ' + $Action) }
    }
}
catch {
    $msg = $_.Exception.Message
    try { Write-WebLog ('ERR ' + $Action + ' ' + $Name + ' : ' + $msg) } catch { }
    Emit @{ ok = $false; error = $msg }
}
