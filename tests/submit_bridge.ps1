# Exercise the actual submit branches without loading profiles or contacting a server.
$ErrorActionPreference = 'Stop'
$ScriptDir = Join-Path $PSScriptRoot '../webui/backend/ps'
$Utf8NoBom = [Text.UTF8Encoding]::new($false)
$tokens = $errors = $null
$tree = [System.Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $ScriptDir 'hf_web.ps1'), [ref]$tokens, [ref]$errors)
if ($errors) { throw ($errors -join "`n") }
$names = 'Send-FileToServer','Get-SftpAuth','Assert-NodeName','Quote-Bash','Add-GpuGuard'
foreach ($name in $names) {
    $fn = $tree.Find({param($a) $a -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $a.Name -eq $name}, $true)
    if (!$fn) { throw "Missing bridge helper $name" }
    . ([scriptblock]::Create($fn.Extent.Text))
}

Add-Type @'
public static class HfSsh {
    public static bool succeed;
    public static string call;
    public static bool Upload(string h,int p,string u,string pw,string fp,string src,string dst) {
        call = fp + "|" + src + "|" + dst;
        return succeed;
    }
    public static bool UploadJump(string h,int p,string u,string pw,string fp,string jh,int jp,string ju,string jpw,string jfp,string src,string dst) {
        call = fp + "+" + jfp + "|" + src + "|" + dst;
        return succeed;
    }
    public static bool Upload(string h,int p,string u,string pw,string fp,string src,string dst,bool overwrite) {
        call = fp + "|" + src + "|" + dst + "|overwrite=" + (overwrite ? "1" : "0");
        return succeed && overwrite;
    }
    public static bool UploadJump(string h,int p,string u,string pw,string fp,string jh,int jp,string ju,string jpw,string jfp,string src,string dst,bool overwrite) {
        call = fp + "+" + jfp + "|" + src + "|" + dst + "|overwrite=" + (overwrite ? "1" : "0");
        return succeed && overwrite;
    }
}
'@
$Srv = @{host='example.invalid'; port=22; user='tester'}
$Nodes = @('compute')
$JumpHost = 'jump.invalid'; $JumpPort = 22; $JumpUser = 'tester'
function Get-AuthPassword { 'dummy' }
function Get-JumpPassword { 'dummy' }
function Get-TrustedFp { if ($trusted) { 'target' } }
function Get-JumpTrustedFp { 'jump' }
function Get-WsPayload {
    @{name='sample'; node='compute'; workspace=@{remoteDir='/workspace'; uuid='abc'}
      gpuIds=@(); command='bash run.sh'; spec=@{program='custom'}; localZipPath=$fixture}
}
function Invoke-WsGitFetch { $true }
function Resolve-WsPackageZip { @{Path='sample.zip'} }
function Export-WsGitBlob($src,$dest) {
    $script:source = $dest
    Copy-Item -LiteralPath $fixture -Destination $dest
    return 0
}
function Test-WsZip { $true }
function Invoke-RemoteWs($mode,$json) {
    $events.Add($mode)
    @{Out='{"ok":true,"taskDir":"/task"}'}
}
function Parse-WsBlock($text) { $text | ConvertFrom-Json }
function Invoke-NodeBash($node,$body) {
    $events.Add('node')
    @{Code=0; Out="PID=123`n"}
}
function Emit($obj) { $script:result = $obj }

$fixture = Join-Path $PSScriptRoot '../examples/self-check/AFcheckOK.zip'
$clauses = $tree.FindAll({param($a) $a -is [System.Management.Automation.Language.SwitchStatementAst]}, $true).Clauses
foreach ($action in 'ws_submit_custom','ws_submit') {
    $branch = $clauses | Where-Object { $_.Item1.Value -eq $action }
    if (!$branch) { throw "Missing $action" }
    $submit = [scriptblock]::Create($branch.Item2.Extent.Text.Substring(1, $branch.Item2.Extent.Text.Length - 2))
    foreach ($JumpEnabled in $false,$true) {
        foreach ($case in 'success','rejected','untrusted') {
            $source = $fixture
            $events = [Collections.Generic.List[string]]::new()
            $result = $null
            $trusted = $case -ne 'untrusted'
            [HfSsh]::succeed = $case -eq 'success'
            [HfSsh]::call = ''
            & $submit
            $fp = if ($JumpEnabled) { 'target+jump' } else { 'target' }
            $expected = if ($trusted) { "$fp|$source|/task/.atomflow_pkg.zip" } else { '' }
            if ([HfSsh]::call -ne $expected) { throw "$action $case wrong upload: $([HfSsh]::call) $($result.error)" }
            $sequence = if ($case -eq 'success') { 'prepare_submit,extract_package,node,node,finalize_submit' } else { 'prepare_submit,finalize_submit' }
            if (!$result -or $result.ok -ne [HfSsh]::succeed -or ($events -join ',') -ne $sequence) {
                throw "$action $case unexpected events $events $($result.error)"
            }
        }
    }
}

# Exercise the real nodes branch without executing SSH.
function Invoke-HfSSH($body) { $script:snapshot = $body; return @{Code=0; Out=''} }
$fn = $tree.Find({param($a) $a -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $a.Name -eq 'Assert-Node'}, $true)
. ([scriptblock]::Create($fn.Extent.Text))
$branch = $clauses | Where-Object { $_.Item1.Value -eq 'nodes' }
$probe = [scriptblock]::Create($branch.Item2.Extent.Text.Substring(1, $branch.Item2.Extent.Text.Length - 2))
$Nodes = @('node04','node20')
$Node = 'node20'
& $probe
if (!$snapshot.Contains('NODES="node20"') -or !$snapshot.Contains('timeout 10 ssh')) { throw 'wrong target' }
$Node = ''
& $probe
if (!$snapshot.Contains('NODES="node04 node20"')) { throw 'cluster list lost' }
$Node = 'node21'
$blocked = $false
try { & $probe } catch { $blocked = $true }
if (!$blocked) { throw 'unexpected node accepted' }

$gpuLaunch = Add-GpuGuard @{gpuIds=@(0); approvedPids=@()} 'bash start.sh full'
if (!$gpuLaunch.Contains('. /etc/profile') -or $gpuLaunch.IndexOf('. /etc/profile') -gt $gpuLaunch.IndexOf('nvidia-smi') -or !$gpuLaunch.EndsWith('bash start.sh full')) { throw 'Missing GPU environment or guard' }
if ((Add-GpuGuard @{gpuIds=@()} 'bash run.sh') -ne 'bash run.sh') { throw 'Unexpected CPU environment change' }
