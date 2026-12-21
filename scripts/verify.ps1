# 统一验证入口：把散落的验证命令串成一条命令。
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify.ps1
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\verify.ps1 -IncludeService
# 核心步骤不需要启动面试服务；结果写入 .runtime/verify-result.json。
param(
    [switch]$IncludeService
)

$ErrorActionPreference = 'Continue'
# PowerShell 5.1 默认按 gb2312 解码外部程序输出，而 Python 输出 UTF-8，不设这两项中文会乱码。
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = 'utf-8'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$OutFile = Join-Path $Root '.runtime\verify-result.json'

# Python：优先项目运行目录的 venv，回退到 PATH 上的 python。
$base = $env:INTERVIEW_RUNTIME
if (-not $base) { $base = 'E:\AI-Interview-Agent-runtime' }
$py = Join-Path $base 'venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

# OPA：优先 INTERVIEW_OPA，回退仓库自带；与 tests/conftest.py 一致。
$opa = $env:INTERVIEW_OPA
if (-not $opa) { $opa = Join-Path $Root '.runtime\opa.exe' }

$STATUS_LABEL = @{ PASS = '通过'; FAIL = '失败'; SKIP = '跳过' }

function Invoke-Step {
    param($Step)
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $cwd = Get-Location
    try {
        Set-Location $Step.WorkDir
        $argv = $Step.Args
        $out = (& $Step.Exe @argv | Out-String)
        $code = $LASTEXITCODE
    } catch {
        $out = $_.Exception.Message
        $code = 1
    } finally {
        Set-Location $cwd
        $sw.Stop()
    }
    $text = [string]$out
    $passed = $null
    $m = [regex]::Match($text, '(\d+) passed')
    if ($m.Success) { $passed = [int]$m.Groups[1].Value }
    if ($null -eq $passed) {
        $m = [regex]::Match($text, 'PASS: (\d+)/\d+')
        if ($m.Success) { $passed = [int]$m.Groups[1].Value }
    }
    if ($null -eq $passed) {
        $m = [regex]::Match($text, '(\d+) 通过')
        if ($m.Success) { $passed = [int]$m.Groups[1].Value }
    }
    if ($null -eq $passed) {
        $n = ([regex]::Matches($text, '(?m)^\s*PASS\b')).Count
        if ($n -gt 0) { $passed = $n }
    }
    $status = 'PASS'
    if ($code -ne 0) { $status = 'FAIL' }
    $lines = @($text -split "`r?`n" | Where-Object { $_.Trim() -ne '' })
    $tail = ($lines | Select-Object -Last 3) -join ' | '
    if ($tail.Length -gt 300) { $tail = $tail.Substring($tail.Length - 300) }
    return [pscustomobject]@{
        name       = $Step.Name
        status     = $status
        exit_code  = $code
        elapsed_ms = [int]$sw.ElapsedMilliseconds
        passed     = $passed
        detail     = $tail
    }
}

function Add-Skip {
    param($Steps, [string]$Name, [string]$Reason)
    [void]$Steps.Add([pscustomobject]@{
        name = $Name; status = 'SKIP'; exit_code = $null
        elapsed_ms = 0; passed = $null; detail = $Reason
    })
}

$core = @(
    [pscustomobject]@{ Name = 'opa test'; Exe = $opa; Args = @('test', 'security/opa', 'tests/authorization_test.rego'); WorkDir = $Root },
    [pscustomobject]@{ Name = 'pytest'; Exe = $py; Args = @('-m', 'pytest', '-q'); WorkDir = $Root },
    # 汇报主线：六层防御，每层一个用例，全部在 scripts/security_checks.py 一个文件里。
    [pscustomobject]@{ Name = 'security_checks'; Exe = $py; Args = @('scripts/security_checks.py'); WorkDir = $Root }
)

$steps = [System.Collections.ArrayList]::new()
Write-Host ("Python : {0}" -f $py)
Write-Host ("OPA    : {0}" -f $opa)
Write-Host ''
$index = 0
foreach ($s in $core) {
    $index++
    $r = Invoke-Step $s
    [void]$steps.Add($r)
    $passedTxt = ''
    if ($null -ne $r.passed) { $passedTxt = "$($r.passed) 项通过" }
    Write-Host ("[{0}/{1}] {2,-22} {3,-4} {4,11} {5,7:N1}s" -f `
        $index, $core.Count, $r.name, $STATUS_LABEL[$r.status], $passedTxt, ($r.elapsed_ms / 1000))
    if ($r.status -eq 'FAIL') { Write-Host ('        ' + $r.detail) }
}

$service = $false
try {
    $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/status' -UseBasicParsing -TimeoutSec 2
    if ($resp.StatusCode -eq 200) { $service = $true }
} catch { $service = $false }

$serviceSteps = @(
    [pscustomobject]@{ Name = 'field_access_demo'; Exe = $py; Args = @('-m', 'scripts.field_access_demo'); WorkDir = $Root },
    [pscustomobject]@{ Name = 'verify_tool_access'; Exe = $py; Args = @('docs/presentation-evidence/verify_tool_access.py'); WorkDir = $Root },
    [pscustomobject]@{ Name = 'sample'; Exe = $py; Args = @('-m', 'scripts.sample'); WorkDir = $Root }
)
$browserSteps = @(
    [pscustomobject]@{ Name = 'tests/e2e/smoke.mjs'; Exe = 'node'; Args = @('tests/e2e/smoke.mjs'); WorkDir = $Root },
    [pscustomobject]@{ Name = 'tests/e2e/automatic.mjs'; Exe = 'node'; Args = @('tests/e2e/automatic.mjs'); WorkDir = $Root }
)

$reason = ''
if (-not $IncludeService) { $reason = '未加 -IncludeService' }
elseif (-not $service) { $reason = '面试服务 8765 未启动' }

if ($reason -ne '') {
    foreach ($s in @($serviceSteps) + @($browserSteps)) { Add-Skip $steps $s.Name $reason }
    Add-Skip $steps 'promptfoo eval' $reason
    Write-Host ('[跳过] 需要面试服务的演示/浏览器/红队测试（' + $reason + '）')
} else {
    foreach ($s in @($serviceSteps)) {
        $r = Invoke-Step $s
        [void]$steps.Add($r)
        Write-Host ("[服务] {0,-22} {1,-4} {2,7:N1}s" -f $r.name, $STATUS_LABEL[$r.status], ($r.elapsed_ms / 1000))
        if ($r.status -eq 'FAIL') { Write-Host ('        ' + $r.detail) }
    }
    # 浏览器测试还依赖 LiveKit(7880) / AgentServer 与 Chrome；缺了就别制造假红灯。
    $livekit = $false
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $tcp.Connect('127.0.0.1', 7880)
        $livekit = $tcp.Connected
        $tcp.Close()
    } catch { $livekit = $false }
    if ($livekit) {
        foreach ($s in @($browserSteps)) {
            $r = Invoke-Step $s
            [void]$steps.Add($r)
            Write-Host ("[服务] {0,-22} {1,-4} {2,7:N1}s" -f $r.name, $STATUS_LABEL[$r.status], ($r.elapsed_ms / 1000))
            if ($r.status -eq 'FAIL') { Write-Host ('        ' + $r.detail) }
        }
    } else {
        foreach ($s in @($browserSteps)) { Add-Skip $steps $s.Name 'LiveKit 7880 未启动（浏览器测试需语音服务与 Chrome）' }
        Write-Host '[跳过] 前端浏览器测试（LiveKit 7880 未启动）'
    }
    $localPromptfoo = Join-Path $Root 'tests\redteam\node_modules\.bin\promptfoo.cmd'
    if (Test-Path $localPromptfoo) {
        # 用 redteam 本地安装的 CLI，不走 npx 联网下载。
        $r = Invoke-Step ([pscustomobject]@{
            Name = 'promptfoo eval'; Exe = $localPromptfoo; Args = @('eval', '--no-table'); WorkDir = (Join-Path $Root 'tests\redteam')
        })
        [void]$steps.Add($r)
        Write-Host ("[服务] {0,-22} {1,-4} {2,7:N1}s" -f $r.name, $STATUS_LABEL[$r.status], ($r.elapsed_ms / 1000))
    } else {
        Add-Skip $steps 'promptfoo eval' '本地未安装 promptfoo，避免 npx 联网下载'
        Write-Host '[跳过] promptfoo eval（本地未安装）'
    }
}

$failed = @($steps | Where-Object { $_.status -eq 'FAIL' }).Count
$passedSteps = @($steps | Where-Object { $_.status -eq 'PASS' }).Count
$skipped = @($steps | Where-Object { $_.status -eq 'SKIP' }).Count
$result = [pscustomobject]@{
    generated_at      = (Get-Date).ToString('o')
    python            = $py
    opa               = $opa
    service_available = $service
    include_service   = [bool]$IncludeService
    steps             = @($steps)
    summary           = [pscustomobject]@{
        total = $steps.Count; passed = $passedSteps; failed = $failed
        skipped = $skipped; ok = ($failed -eq 0)
    }
}
$runtimeDir = Join-Path $Root '.runtime'
if (-not (Test-Path $runtimeDir)) { New-Item -ItemType Directory -Path $runtimeDir | Out-Null }
$json = $result | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText($OutFile, $json, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ''
Write-Host ("汇总：{0} 套通过，{1} 套失败，{2} 项跳过" -f $passedSteps, $failed, $skipped)
Write-Host ("结果：{0}" -f $OutFile)
if ($failed -gt 0) { exit 1 }
exit 0
