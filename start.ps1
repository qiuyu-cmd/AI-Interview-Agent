param([switch]$Build,[switch]$NoBrowser)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$base=if($env:INTERVIEW_RUNTIME){$env:INTERVIEW_RUNTIME}else{'E:\AI-Interview-Agent-runtime'}
$python=Join-Path $base 'venv\Scripts\python.exe'
$lk=Join-Path $base 'livekit-server.exe'
$asr=Join-Path $base 'vosk-model-small-cn-0.22\am\final.mdl'
foreach ($file in @($python, $lk, $asr)) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Missing runtime dependency: $file. Run scripts\setup.ps1 first."
    }
}
$logs=Join-Path $PSScriptRoot '.runtime'
New-Item -Type Directory -Path $logs -Force | Out-Null
if ($Build -or !(Test-Path 'frontend\dist\index.html')) {
    Push-Location frontend
    try { & npm.cmd run build
        if($LASTEXITCODE){ throw 'Frontend build failed' }
    } finally {Pop-Location}
}
function Start-InterviewService($name,$exe,$arguments) {
    $record=Join-Path $logs "$name.pid"
    if(Test-Path $record){
        $existing=Get-Process -Id ([int](Get-Content $record)) -ErrorAction SilentlyContinue
        if($existing -and $existing.Path -eq $exe){
            $current=Get-CimInstance Win32_Process -Filter "ProcessId=$($existing.Id)"
            if ($current.CommandLine.Contains(($arguments -join ' '))) {return}
        }
    }
    $process=Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput "$logs\$name.out.log" -RedirectStandardError "$logs\$name.err.log" -PassThru
    $process.Id | Set-Content $record
}
$opa=Join-Path $logs 'opa.exe'
if(!(Test-Path $opa)){
    $source=Join-Path $PSScriptRoot '..\agent-security-demo\.runtime\opa.exe'
    if(!(Test-Path $source)){throw 'Place trusted OPA v1 binary in .runtime/opa.exe'}
    Copy-Item -LiteralPath $source -Destination $opa
}
& $opa check security/opa
if($LASTEXITCODE){throw 'OPA policy validation failed'}
$policyVersion = & $opa eval --format raw --fail --data security/opa data.interview.version
if ($LASTEXITCODE -or [string]::IsNullOrWhiteSpace($policyVersion)) {
    throw 'Cannot read data.interview.version from the local OPA policy.'
}
Start-InterviewService 'opa' $opa @('run','--server','--addr=127.0.0.1:8791','--authorization=basic','--log-level=error','security/opa')
$env:PYTHONUTF8='1'
$env:PYTHONUNBUFFERED='1'
# Bound CPU/thread pools inside this launch only, especially on high-core Windows hosts.
$env:OPENBLAS_NUM_THREADS='1'
$env:OMP_NUM_THREADS='1'
$env:MKL_NUM_THREADS='1'
$env:TOKIO_WORKER_THREADS='2'
$env:RAYON_NUM_THREADS='2'
$secretFile=Join-Path $logs 'livekit.secret'
if (!(Test-Path $secretFile)) {
    $secret= & $python -c "import secrets;print(secrets.token_hex(32))"
    if (!$secret) {throw 'LiveKit secret generation failed'}
    $secret | Set-Content -LiteralPath $secretFile -Encoding ASCII
}
$env:LIVEKIT_KEYS='interview: '+(Get-Content -LiteralPath $secretFile)
try {
    Start-InterviewService 'livekit' $lk @('--bind','127.0.0.1','--udp-port','7882','--rtc.enable_loopback_candidate')
} finally {
    Remove-Item Env:LIVEKIT_KEYS
}
Start-InterviewService 'agent' $python @('-m','voice.server')
Start-InterviewService 'api' $python @('-m','uvicorn','backend.api:app','--host','127.0.0.1','--port','8765')
for($i=0;$i -lt 110;$i++){
    try {
        $ok=Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/status' -TimeoutSec 2
        $agent=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8766/' -TimeoutSec 2
        if($ok.ready -and $ok.pdp -ceq $policyVersion -and $agent.StatusCode -eq 200){Write-Host "Interview ready: http://127.0.0.1:8765 ($policyVersion)"
            if(!$NoBrowser){ Start-Process 'http://127.0.0.1:8765' }
            exit 0}
    }catch{}
    Start-Sleep -Milliseconds 500
}
throw 'Check .runtime logs for api, agent and livekit'
