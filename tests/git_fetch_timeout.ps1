# Local-only Git remote. Exercise the production helper without SSH or credentials.
$ErrorActionPreference = 'Stop'
$tokens = $errors = $null
$tree = [Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $PSScriptRoot '../webui/backend/ps/hf_web.ps1'), [ref]$tokens, [ref]$errors)
if ($errors) { throw ($errors -join "`n") }
foreach ($name in 'Invoke-WsGitFetch','Get-WsRepoZips','Resolve-WsPackageZip') {
    $fn = $tree.Find({param($a) $a -is [Management.Automation.Language.FunctionDefinitionAst] -and $a.Name -eq $name}, $true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
$root = Join-Path ([IO.Path]::GetTempPath()) ('af fetch ' + [guid]::NewGuid().ToString('N'))
$Cfg = @{repoDir=$root; branch='main'}
try {
    git init -q -b main $root
    $null = New-Item -ItemType Directory (Join-Path $root 'scripts')
    Set-Content (Join-Path $root 'scripts/sample.zip') 'fixture'
    git -C $root add scripts/sample.zip
    git -C $root -c user.name=fixture -c user.email=test@example.invalid -c commit.gpgsign=false commit -qm fixture
    git -C $root remote add origin .
    if (-not (Invoke-WsGitFetch)) { throw 'Local fetch failed' }
    git -C $root config remote.origin.uploadpack 'sleep 20; git-upload-pack'
    $watch = [Diagnostics.Stopwatch]::StartNew()
    if (Invoke-WsGitFetch 750) { throw 'Slow fetch succeeded unexpectedly' }
    $watch.Stop()
    if ($watch.ElapsedMilliseconds -lt 700 -or $watch.ElapsedMilliseconds -gt 6000) { throw "Unexpected duration: $watch" }
    if ((Resolve-WsPackageZip 'sample').Path -ne 'scripts/sample.zip') { throw 'Cache unavailable' }
    if (Resolve-WsPackageZip 'missing') { throw 'Unexpected package' }
    Write-Output "Fetch timeout and cached package OK: $($watch.ElapsedMilliseconds) ms"
} finally {
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}
