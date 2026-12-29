# Portable build only. Never installs to LOCALAPPDATA or edits real user profiles.
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
$smoke = Join-Path ([IO.Path]::GetTempPath()) ("af-test-" + [guid]::NewGuid())
$mock = $env:HF_WEB_MOCK
$oldHome = $env:HF_ASSISTANT_DIR
$oldData = $env:HF_WEB_DATA
try {
    python desktop/collect_notices.py
    if ($LASTEXITCODE) { throw 'Dependency notices failed' }
    python -m PyInstaller --noconfirm --clean --distpath desktop/dist --workpath desktop/build desktop/AtomFlow.spec
    if ($LASTEXITCODE) { throw 'Packaging failed' }
    $dest = Join-Path $PSScriptRoot 'dist/AtomFlow-M7'
    if (Test-Path $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
    Move-Item desktop/dist/AtomFlow $dest
    Rename-Item "$dest/AtomFlow.exe" AtomFlow-M7.exe
    Copy-Item hf.ps1,hf.cmd,_hfssh.cs,config.example.json,LICENSE,THIRD_PARTY_NOTICES.md,licenses,next/M7.md -Destination $dest -Recurse
    Copy-Item config.example.json "$dest/config.json"
    '2.0.0-preview.7' | Set-Content "$dest/VERSION" -Encoding ascii
    New-Item "$dest/runtime","$dest/webui/backend/ps" -ItemType Directory -Force | Out-Null
    Copy-Item -Recurse desktop/vendor/ssh "$dest/runtime/ssh"
    Copy-Item webui/backend/ps/gpu_env.sh "$dest/webui/backend/ps"
    $env:HF_WEB_MOCK = '1'
    $env:HF_ASSISTANT_DIR = $smoke
    $env:HF_WEB_DATA = "$smoke/webui-m7"
    $test = Start-Process "$dest/AtomFlow-M7.exe" -ArgumentList '--self-test' -PassThru -Wait
    if ($test.ExitCode -ne 0) { throw 'Desktop self-test failed' }
} finally {
    $env:HF_WEB_MOCK = $mock
    $env:HF_ASSISTANT_DIR = $oldHome
    $env:HF_WEB_DATA = $oldData
    if (Test-Path $smoke) { Remove-Item -LiteralPath $smoke -Recurse -Force }
    Pop-Location
}
