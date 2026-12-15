Set-Location -LiteralPath $PSScriptRoot
$base=if($env:INTERVIEW_RUNTIME){$env:INTERVIEW_RUNTIME}else{'E:\AI-Interview-Agent-runtime'}
foreach($name in @('api','agent','livekit','opa')){
    $file=".runtime\$name.pid"
    if(!(Test-Path $file)){continue}
    $number=[int](Get-Content $file)
    $proc=Get-CimInstance Win32_Process -Filter "ProcessId=$number"
    $exe=if($name -eq 'opa'){Join-Path $PSScriptRoot '.runtime\opa.exe'}elseif($name -eq 'livekit'){Join-Path $base 'livekit-server.exe'}else{Join-Path $base 'venv\Scripts\python.exe'}
    $expected=@{opa='run --server --addr=127.0.0.1:8791';api='uvicorn backend.api:app.*8765';agent='-m voice\.server';livekit='--bind 127.0.0.1.*--udp-port 7882'}
    if($proc -and $proc.ExecutablePath -eq $exe -and $proc.CommandLine -match $expected[$name]){
        Stop-Process -Id $number -ErrorAction SilentlyContinue
        Wait-Process -Id $number -Timeout 5 -ErrorAction SilentlyContinue
    }
    Remove-Item -LiteralPath $file
}
