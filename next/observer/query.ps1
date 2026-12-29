# Windows PowerShell 5.1. Fixed read operations only. Secrets never cross stdout.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
function Read-Endpoint($end, $prefix) {
    $fpPath = Join-Path $credDir $(if ($prefix) {'jump_fingerprint.txt'} else {'hostfingerprint.txt'})
    $fp = (Get-Content -Raw -LiteralPath $fpPath).Trim()
    if ($fp -notmatch '^([a-fA-F0-9]{2}:){31}[a-fA-F0-9]{2}$' -or $fp -cne $end.fingerprint) {
        throw 'Fingerprint unavailable or changed'
    }
    $credential = Import-Clixml -LiteralPath (Join-Path $credDir ($prefix + 'cred.xml'))
    if ($credential -isnot [PSCredential] -or $credential.UserName -cne $end.user) {
        throw 'Wrong Windows user or credential'
    }
    return $credential.GetNetworkCredential().Password
}
function Encode([string]$value) {
    return [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($value))
}
try {
    $request = [Console]::ReadLine() | ConvertFrom-Json
    if ($request.op -notin @('list','monitor','ssh','history')) { throw 'Invalid operation' }
    $credDir = $request.credDir
    $server = $request.endpoint
    $relay = $request.jump
    $secret = Read-Endpoint $server ''
    if ($relay) { $jumpSecret = Read-Endpoint $relay 'jump_' }

    $assembly = Join-Path $env:LOCALAPPDATA "Programs/AtomFlow/runtime/ssh/Posh-SSH/4.0.0/Assembly"
    $dll = Join-Path $assembly 'Renci.SshNet.dll'
    foreach ($name in @('BouncyCastle.Cryptography.dll','System.Memory.dll','System.Buffers.dll','System.Runtime.CompilerServices.Unsafe.dll','System.Numerics.Vectors.dll','Microsoft.Bcl.AsyncInterfaces.dll','System.Threading.Tasks.Extensions.dll','System.Formats.Asn1.dll','Microsoft.Extensions.DependencyInjection.Abstractions.dll','Microsoft.Extensions.Logging.Abstractions.dll')) {
        $lib = Join-Path $assembly $name
        if (Test-Path -LiteralPath $lib) { [void][Reflection.Assembly]::LoadFrom($lib) }
    }
    [void][Reflection.Assembly]::LoadFrom($dll)
    $net = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\netstandard.dll"
    Add-Type -Path (Join-Path $PSScriptRoot '_hfssh.cs') -ReferencedAssemblies @($dll,$net)
    if ($request.op -eq 'list') {
        if ($relay) {
            $raw = [HfSsh]::ListFilesJump($server.host,$server.port,$server.user,$secret,$server.fingerprint,$relay.host,$relay.port,$relay.user,$jumpSecret,$relay.fingerprint,$request.path)
        } else {
            $raw = [HfSsh]::ListFiles($server.host,$server.port,$server.user,$secret,$server.fingerprint,$request.path)
        }
        if ($raw.StartsWith('ERR|')) { throw 'SFTP error' }
    } else {
        if ($request.op -eq 'history') {
            $w = $request.workspace
            $payload = Encode ($w | ConvertTo-Json -Compress)
            $pre = "import base64,json,sys;w=json.loads(base64.b64decode('$payload'));sys.argv=['scan',w['root'],w['uuid'],w['identifier']]"
            $body = $pre + "`n" + [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'scan.py'))
            $run = 'python3 -I -B -'
        } else {
            $nodes = @($request.nodes)
            foreach ($item in $nodes) {
                if ($item -cnotmatch '^[a-zA-Z0-9][a-zA-Z0-9._-]{0,31}$') { throw 'Invalid node' }
            }
            $mode = if ($request.op -eq 'ssh') {'ssh'} else {'auto'}
            $body = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'monitor.sh')).Replace('{{MODE}}',$mode).Replace('{{NODES}}',($nodes -join ' '))
            $body = $body.Replace("BatchMode=yes","BatchMode=yes -o UpdateHostKeys=no -o ControlMaster=no -o ControlPath=none")
            $run = 'bash -s'
        }
        $command = 'echo ' + (Encode ($body -replace "`r`n","`n")) + ' | base64 -d | ' + $run
        if ($relay) {
            $raw = [HfSsh]::RunJump($server.host,$server.port,$server.user,$secret,$server.fingerprint,$relay.host,$relay.port,$relay.user,$jumpSecret,$relay.fingerprint,$command)
        } else {
            $raw = [HfSsh]::Run($server.host,$server.port,$server.user,$secret,$server.fingerprint,$command)
        }
        if (!$raw.StartsWith('OK|0|')) { throw 'Read failed' }
        $raw = $raw.Substring(5)
    }
    [Console]::WriteLine('M2|' + (Encode $raw))
} catch {
    [Console]::WriteLine('M2_ERROR')
    exit 1
}
