# Windows PowerShell 5.1. Fixed workspace operations. Secrets never cross stdout.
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
    if ($request.op -notin @('list','monitor','ssh','history','dispatch','download')) { throw 'Invalid operation' }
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
    if ($request.op -eq 'download') {
        if ($request.key -cnotmatch '^[a-f0-9]{32}$' -or $request.relative -match '(^/|\\|(^|/)\.\.(/|$))') { throw 'Invalid download' }
        $remote = $request.workspace.root.TrimEnd('/') + '/AtomFlow/m5-' + $request.key + '/' + $request.relative
        if ([IO.File]::Exists($request.local)) { throw 'Local conflict' }
        if ($relay) {
            $ok = [HfSsh]::DownloadJump($server.host,$server.port,$server.user,$secret,$server.fingerprint,$relay.host,$relay.port,$relay.user,$jumpSecret,$relay.fingerprint,$remote,$request.local)
        } else {
            $ok = [HfSsh]::Download($server.host,$server.port,$server.user,$secret,$server.fingerprint,$remote,$request.local)
        }
        if (!$ok) { throw 'Download failed' }
        $raw = 'downloaded'
    } elseif ($request.op -eq 'list') {
        if ($relay) {
            $raw = [HfSsh]::ListFilesJump($server.host,$server.port,$server.user,$secret,$server.fingerprint,$relay.host,$relay.port,$relay.user,$jumpSecret,$relay.fingerprint,$request.path)
        } else {
            $raw = [HfSsh]::ListFiles($server.host,$server.port,$server.user,$secret,$server.fingerprint,$request.path)
        }
        if ($raw.StartsWith('ERR|')) { throw 'SFTP error' }
    } else {
        if ($request.op -eq 'dispatch') {
            $node = $request.node
            if ($node -cnotmatch '^[a-zA-Z0-9][a-zA-Z0-9._-]{0,31}$') { throw 'Invalid node' }
            $job = $request.job
            if ($job.key -cnotmatch '^[a-f0-9]{32}$') { throw 'Invalid ID' }
            if ($job.action -eq 'launch') {
                $local = $request.local
                $remote = $job.workspace.root.TrimEnd('/') + '/AtomFlow/m5-' + $job.key + '/input.json'
                if ($relay) {
                    $ok = [HfSsh]::UploadJump($server.host,$server.port,$server.user,$secret,$server.fingerprint,$relay.host,$relay.port,$relay.user,$jumpSecret,$relay.fingerprint,$local,$remote,$false)
                } else {
                    $ok = [HfSsh]::Upload($server.host,$server.port,$server.user,$secret,$server.fingerprint,$local,$remote,$false)
                }
                if (!$ok) { throw 'Transfer failed' }
            }
            $payload = Encode ($job | ConvertTo-Json -Compress -Depth 5)
            $body = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'scan.py')) + "`n" + [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'worker.py'))
            if ($job.action -in @('files','details','gpu')) {
                $body += "`n" + [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'results.py'))
            }
            $body += "`nprint('AF5|' + json.dumps(operate(json.loads(base64.b64decode('$payload')))))"
            $run = "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ControlPath=none -o ConnectTimeout=8 $node bash -l -s"
            $body = "python3 -I -B - <<'AF5_EOF'`n" + $body + "`nAF5_EOF`n"
        } elseif ($request.op -eq 'history') {
            $w = $request.workspace
            $payload = Encode ($w | ConvertTo-Json -Compress)
            $pre = "import base64,json,sys;w=json.loads(base64.b64decode('$payload'));sys.argv=['scan',w['root'],w['uuid'],w['identifier']]"
            $body = $pre + "`n" + [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'scan.py'))
            $body += "`nprint(json.dumps(scan(*sys.argv[1:]), ensure_ascii=True))"
            $run = 'python3 -I -B -'
        } else {
            $nodes = @($request.nodes)
            foreach ($item in $nodes) {
                if ($item -cnotmatch '^[a-zA-Z0-9][a-zA-Z0-9._-]{0,31}$') { throw 'Invalid node' }
            }
            $mode = if ($request.op -eq 'ssh') {'ssh'} else {'auto'}
            $body = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'monitor.sh')).Replace('{{MODE}}',$mode).Replace('{{NODES}}',($nodes -join ' '))
            $run = 'bash -s'
        }
        $command = 'echo ' + (Encode ($body -replace "`r`n","`n")) + ' | base64 -d | ' + $run
        if ($request.op -eq 'dispatch') {
            if ($job.action -in @('prepare','launch')) {
                $command = "bash -lc 'if command -v sbatch >/dev/null || command -v squeue >/dev/null; then exit 77; fi; " + $command + "'"
            }
        }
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
