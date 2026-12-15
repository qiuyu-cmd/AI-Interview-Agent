$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$base=if($env:INTERVIEW_RUNTIME){$env:INTERVIEW_RUNTIME}else{'E:\AI-Interview-Agent-runtime'}
New-Item -ItemType Directory -Force -Path $base | Out-Null
$env:INTERVIEW_RUNTIME=$base
$env:UV_CACHE_DIR=Join-Path $base 'uv-cache'
$env:npm_config_cache=Join-Path $base 'npm-cache'
$env:PYTHONUTF8='1'
$python=Join-Path $base 'venv\Scripts\python.exe'
if (!(Test-Path $python)) {
    & uv venv --python 3.12 (Join-Path $base 'venv')
    if ($LASTEXITCODE) {throw 'Could not create Python environment'}
}
& uv pip install --python $python -r requirements.lock
if ($LASTEXITCODE) {throw 'Failed to install Python dependencies'}
if (!(Test-Path (Join-Path $base 'livekit-server.exe'))) {
    & $python scripts/download_lk.py
    if ($LASTEXITCODE) {throw 'LiveKit download failed'}
}
if (!(Test-Path (Join-Path $base 'vosk-model-small-cn-0.22\am\final.mdl'))) {
    & $python scripts/download_asr.py
    if ($LASTEXITCODE) {throw 'Vosk download failed'}
}
Push-Location frontend
try {
    & npm.cmd ci
    if ($LASTEXITCODE) {throw 'Frontend installation failed'}
    & npm.cmd run build
    if ($LASTEXITCODE) {throw 'Frontend build failed'}
} finally {Pop-Location}
Write-Host 'Ready. Run start.ps1.'
