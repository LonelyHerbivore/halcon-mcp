<#
Ticket #9 real e2e outer launcher (test side only; product untouched).

复用 Ticket #8 wave-04 的外层守卫设计（PID + StartTime 身份核验，无命令行关键词
批量杀）。区别：#9 的被测脚本自己已经会拉起 Runtime 服务与 HALCON Worker，因此
这里只负责「脚本本身被强杀时，把它留下的整棵树定向收掉」。

身份核验规则（与 #8 一致）：
  * 用 Start-Process -PassThru 启动被测脚本，立刻记录真实 PID 与 StartTime；
  * 轮询 WaitForExit(min(poll, remaining)) 直到脚本退出或达到硬限；
  * 运行期间快照后代 PID -> StartTime（同一来源 Get-Process StartTime）；
  * 硬限触发或非零退出时，只对「重新读到的 StartTime 与记录一致」的 PID 动手；
  * 从不使用命令行关键词决定杀谁；证据不足 -> 不杀、记录、exit 3。

用法：
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File run_e2e.ps1 `
      -Workdir "<abs workdir>" -RuntimePython "<abs runtime python>"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Workdir,
    [string]$RuntimePython = 'D:/Halcon MCP/.venv-runtime/Scripts/python.exe',
    [int]$HardLimitSeconds = 900,
    # 仅用于守卫自检：把被测脚本换成一个轻量替身，默认值就是正式 e2e。
    [string]$ScriptPath = 'D:/Halcon MCP/scripts/e2e_ticket09_deadline.py',
    [string]$PythonPath = 'D:/Halcon MCP/.venv/Scripts/python.exe'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$MainRoot = 'D:/Halcon MCP'
$E2EScript = $ScriptPath
$Python = $PythonPath
$HardLimitMs = $HardLimitSeconds * 1000
# 1s 轮询：短命进程树也要在存活期间被抓到身份（PID -> StartTime）。
$PollMs = 1000

$Workdir = [System.IO.Path]::GetFullPath($Workdir)
$RuntimePython = [System.IO.Path]::GetFullPath($RuntimePython)

if (-not (Test-Path -LiteralPath $E2EScript)) {
    # 不用 Write-Error：配合 $ErrorActionPreference='Stop' 它会抛终止错误，
    # 脚本以 1 结束，丢掉这里约定的「环境不满足」退出码 2。
    [Console]::Error.WriteLine("e2e script not found: $E2EScript")
    exit 2
}

# workdir 必须不存在或为空：本次产物不与旧运行混在一起（失败日志也不覆盖）。
# 例外：被测脚本本身允许放在 workdir 里（-ScriptPath 指到这里），那么它和被脚本
# 显式声明的运行计划文件不算「旧运行残留」，否则这种用法永远无法启动。
# 只豁免两个**精确路径**：-ScriptPath 指向的文件，以及本次 workdir 下的
# RUN-PLAN.md。按绝对路径逐字比对，不做文件名匹配——否则任何同名文件都能混进来，
# 「非空即拒」这道防跨轮证据混用的闸门就形同虚设。
$SeedAllowed = @()
if ($ScriptPath) {
    $SeedAllowed += [System.IO.Path]::GetFullPath($ScriptPath)
}
$SeedAllowed += [System.IO.Path]::GetFullPath((Join-Path $Workdir 'RUN-PLAN.md'))
if (Test-Path -LiteralPath $Workdir) {
    $existing = @(Get-ChildItem -LiteralPath $Workdir -Force)
    $unexpected = @($existing | Where-Object {
        $full = [System.IO.Path]::GetFullPath($_.FullName)
        $isSeed = $false
        foreach ($allowed in $SeedAllowed) {
            if ($full -eq $allowed) { $isSeed = $true; break }
        }
        -not $isSeed
    })
    if ($unexpected.Count -gt 0) {
        $names = @($unexpected | ForEach-Object { $_.Name }) -join ', '
        [Console]::Error.WriteLine(
            "workdir is not empty: $Workdir ($($existing.Count) entries; unexpected: $names)")
        exit 2
    }
} else {
    New-Item -ItemType Directory -Path $Workdir -Force | Out-Null
}

# 进程级临时/缓存重定向（子进程继承；系统环境不改）。
$TempRoot = 'D:/Halcon MCP/tmp'
$PycacheRoot = 'D:/Halcon MCP/.cache/pycache'
foreach ($p in @($TempRoot, $PycacheRoot)) {
    if (-not (Test-Path -LiteralPath $p)) { New-Item -ItemType Directory -Path $p -Force | Out-Null }
}
$env:TEMP = $TempRoot
$env:TMP = $TempRoot
$env:TMPDIR = $TempRoot
$env:PYTHONPYCACHEPREFIX = $PycacheRoot
$env:PYTHONIOENCODING = 'utf-8'

$Meta = Join-Path $Workdir 'run-meta.txt'
$PidTree = Join-Path $Workdir 'pid-tree.json'
$PidExit = Join-Path $Workdir 'pid-exit.json'
$Stdout = Join-Path $Workdir 'run-stdout.log'
$Stderr = Join-Path $Workdir 'run-stderr.log'

function Get-Head([string]$root) {
    try { return ((& git -C $root rev-parse HEAD 2>$null) -join '').Trim() } catch { return 'UNKNOWN' }
}

# 不依赖 Get-FileHash（部分受限会话里该 cmdlet 不可用），直接用 .NET。
function Get-FileSha([string]$path) {
    try {
        $stream = [System.IO.File]::OpenRead($path)
        try {
            $sha = [System.Security.Cryptography.SHA256]::Create()
            try { return ([System.BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-', '').ToLower() }
            finally { $sha.Dispose() }
        } finally { $stream.Dispose() }
    } catch { return 'UNKNOWN' }
}

function Add-Meta([string]$line) { Add-Content -LiteralPath $Meta -Value $line -Encoding UTF8 }

# StartTime of a live PID, normalised to UTC ISO-8601. $null means "not running".
function Get-StartUtc($procId) {
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($null -eq $p) { return $null }
    try { return $p.StartTime.ToUniversalTime().ToString('o') } catch { return $null }
}

# Descendants of $RootId via ParentProcessId only (no CommandLine filter).
function Get-DescendantSnapshot([int]$RootId) {
    $children = @{}
    foreach ($p in (Get-CimInstance Win32_Process)) {
        if ($null -eq $p.ParentProcessId) { continue }
        $parent = [int]$p.ParentProcessId
        if (-not $children.ContainsKey($parent)) { $children[$parent] = @() }
        $children[$parent] += $p
    }
    $result = @()
    $seen = @{}
    $seen[$RootId] = $true
    $queue = New-Object 'System.Collections.Generic.Queue[int]'
    $queue.Enqueue($RootId)
    while ($queue.Count -gt 0) {
        $cur = $queue.Dequeue()
        if (-not $children.ContainsKey($cur)) { continue }
        foreach ($child in $children[$cur]) {
            $cid = [int]$child.ProcessId
            if ($seen.ContainsKey($cid)) { continue }
            $seen[$cid] = $true
            $result += [pscustomobject]@{
                pid          = $cid
                parent_pid   = $cur
                command_line = $child.CommandLine
            }
            $queue.Enqueue($cid)
        }
    }
    return $result
}

# Verified kill: re-read the StartTime of the same PID and act only on identity match.
function Invoke-VerifiedKill([int]$procId, [string]$recordedStart, [string]$reason, [switch]$Tree) {
    $nowStart = Get-StartUtc $procId
    if ($null -eq $nowStart) {
        return [pscustomobject]@{ pid = $procId; action = 'none'; verified = $true; reason = 'already_exited'; start_utc = $recordedStart }
    }
    if ($nowStart -ne $recordedStart) {
        return [pscustomobject]@{
            pid = $procId; action = 'none'; verified = $false
            reason = 'identity_mismatch_stop_and_report'
            expected_start_utc = $recordedStart; actual_start_utc = $nowStart
        }
    }
    $killArgs = if ($Tree) { @('/PID', "$procId", '/T', '/F') } else { @('/PID', "$procId", '/F') }
    $out = (& taskkill $killArgs 2>&1 | Out-String)
    $afterStart = Get-StartUtc $procId
    if ($null -eq $afterStart) {
        return [pscustomobject]@{
            pid = $procId; action = 'taskkill'; verified = $true; reason = $reason
            start_utc = $recordedStart; output = $out.Trim()
        }
    }
    if ($afterStart -ne $recordedStart) {
        return [pscustomobject]@{
            pid = $procId; action = 'none'; verified = $true; reason = 'pid_reused_original_exited'
            start_utc = $recordedStart; expected_start_utc = $recordedStart; actual_start_utc = $afterStart
            output = $out.Trim()
        }
    }
    return [pscustomobject]@{
        pid = $procId; action = 'taskkill'; verified = $false; reason = 'cleanup_failed_still_running'
        start_utc = $recordedStart; output = $out.Trim()
    }
}

# ---- meta header ----
@(
    "started_at=$((Get-Date).ToString('o'))",
    "outer_pid=$PID",
    "launcher=powershell",
    "main_root=$MainRoot",
    "main_root_head=$(Get-Head $MainRoot)",
    "e2e_script=$E2EScript",
    "e2e_script_sha256=$(Get-FileSha $E2EScript)",
    "workdir=$Workdir",
    "runtime_python=$RuntimePython",
    "python=$Python",
    "hard_limit_seconds=$HardLimitSeconds",
    "poll_interval_ms=$PollMs",
    "cleanup_policy=pid+starttime-verified-only",
    "env_TEMP=$env:TEMP",
    "env_PYTHONPYCACHEPREFIX=$env:PYTHONPYCACHEPREFIX",
    "env_scope=this_process_and_children_only",
    "cmd=`"$Python`" `"$E2EScript`" --workdir `"$Workdir`" --runtime-python `"$RuntimePython`"",
    # 外层证据在本脚本退出后才写；配对必须另跑一次（只读两份 JSON）。
    "pair_cmd=`"$Python`" `"$E2EScript`" --workdir `"$Workdir`" --pair-outer `"$Workdir`""
) | Set-Content -LiteralPath $Meta -Encoding UTF8

# ---- read-only inventory of pre-existing halcon workers (never touched) ----
Add-Meta '--- pre-existing halcon worker processes (read-only, not touched) ---'
$pre = Get-CimInstance Win32_Process -Filter "Name like '%python%'" |
    Where-Object { $_.CommandLine -like '*halcon_mcp.runtime.worker*' } |
    Select-Object ProcessId, CreationDate, CommandLine | Format-List | Out-String
Add-Meta $pre

# ---- launch ----
$env:PYTHONPATH = "$MainRoot/src;$MainRoot/scripts"
$argLine = '"' + $E2EScript + '" --workdir "' + $Workdir + '" --runtime-python "' + $RuntimePython + '"'
$outerWatch = [System.Diagnostics.Stopwatch]::StartNew()
$proc = Start-Process -FilePath $Python -ArgumentList $argLine -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $Stdout -RedirectStandardError $Stderr -WorkingDirectory $Workdir
$launchElapsedMs = [int]$outerWatch.ElapsedMilliseconds
$rootPid = [int]$proc.Id
# 句柄必须在 WaitForExit 之前抓一次：Start-Process -PassThru 返回的进程对象
# 在子进程退出后读 ExitCode 可能为空，缓存句柄可以稳定拿到真实退出码。
try { $null = $proc.Handle } catch { }
$rootStart = $null
for ($i = 0; $i -lt 50 -and $null -eq $rootStart; $i++) {
    $rootStart = Get-StartUtc $rootPid
    if ($null -eq $rootStart) { Start-Sleep -Milliseconds 100 }
}
Add-Meta "harness_pid=$rootPid"
Add-Meta "harness_start_utc=$rootStart"
Add-Meta "launch_elapsed_ms=$launchElapsedMs"
if ($null -eq $rootStart) {
    Add-Meta 'launch_error=no_starttime_identity_evidence'
    Add-Meta "finished_at=$((Get-Date).ToString('o'))"
    Add-Meta 'exit_code=3'
    exit 3
}

# ---- poll with hard limit, snapshotting descendants ----
$known = @{}
$known[$rootPid] = $rootStart
$timedOut = $false
$exitObserved = $false
while ($true) {
    $remaining = $HardLimitMs - [int]$outerWatch.ElapsedMilliseconds
    if ($remaining -le 0) { $timedOut = $true; break }
    $waitMs = [Math]::Min($PollMs, $remaining)
    if ($proc.WaitForExit($waitMs)) { $exitObserved = $true; break }
    foreach ($item in (Get-DescendantSnapshot $rootPid)) {
        $cid = [int]$item.pid
        if ($known.ContainsKey($cid)) { continue }
        $childStart = Get-StartUtc $cid
        if ($null -ne $childStart) { $known[$cid] = $childStart }
    }
}
$runElapsedMs = [int]$outerWatch.ElapsedMilliseconds
if ($exitObserved) { $proc.WaitForExit() }
$waitElapsedMs = [int]$outerWatch.ElapsedMilliseconds

# 退出后再快照一次：父进程已死，孤儿仍保留 ParentProcessId，按父关系仍可追溯。
foreach ($item in (Get-DescendantSnapshot $rootPid)) {
    $cid = [int]$item.pid
    if ($known.ContainsKey($cid)) { continue }
    $childStart = Get-StartUtc $cid
    if ($null -ne $childStart) { $known[$cid] = $childStart }
}

# ---- settle exit code ----
$harnessExit = -1
if (-not $timedOut) {
    try { $harnessExit = [int]$proc.ExitCode } catch { $harnessExit = -1 }
}
$exitCode = if ($timedOut) { 124 } else { $harnessExit }
# 正常退出路径上拿不到真实退出码时不能把「未知」当成成功，按证据不足处理。
# 硬限路径的结论来自守卫自身的计时与身份核验，与被测脚本退出码无关。
$evidenceInsufficient = ((-not $timedOut) -and ($harnessExit -eq -1))
$actions = @()

# 硬限触发：先按 /T 收根进程整棵树，再逐个复核已知 PID 的最终状态。
# 正常退出：根进程已走，但它留下的后代仍按身份核验逐个收掉（成功退出也要收，
# 残留本身就是需要记录的偏差，不能因为退出码是 0 就放过）。
$killWatch = [System.Diagnostics.Stopwatch]::StartNew()
if ($timedOut) {
    $actions += Invoke-VerifiedKill -procId $rootPid -recordedStart $rootStart `
        -reason 'hard_limit_exceeded' -Tree
}
foreach ($key in @($known.Keys)) {
    if ($key -eq $rootPid) { continue }
    $actions += Invoke-VerifiedKill -procId $key -recordedStart $known[$key] `
        -reason $(if ($timedOut) { 'residual_after_hard_limit' } else { 'residual_after_root_exit' })
}
$killElapsedMs = [int]$killWatch.ElapsedMilliseconds

foreach ($action in $actions) {
    if (-not $action.verified) { $evidenceInsufficient = $true }
}

# ---- evidence ----
$finalStates = @()
foreach ($key in @($known.Keys)) {
    $nowStart = Get-StartUtc $key
    $finalStates += [pscustomobject]@{
        pid = $key
        recorded_start_utc = $known[$key]
        final_state = if ($null -eq $nowStart) { 'exited' }
                      elseif ($nowStart -eq $known[$key]) { 'still_running' }
                      else { 'pid_reused_original_exited' }
        current_start_utc = $nowStart
    }
}
$stillRunning = @($finalStates | Where-Object { $_.final_state -eq 'still_running' })
if ($stillRunning.Count -gt 0) { $evidenceInsufficient = $true }
# 根进程正常退出后仍需强杀的后代数量：0 表示被测脚本自己收干净了整棵树。
$residualKilled = @($actions | Where-Object {
    $_.action -eq 'taskkill' -and $_.reason -eq 'residual_after_root_exit'
})
$rootKilledByHarness = @($actions | Where-Object { $_.reason -eq 'hard_limit_exceeded' }).Count

[pscustomobject]@{
    root_pid = $rootPid
    root_start_utc = $rootStart
    observed = @(foreach ($key in @($known.Keys)) { [pscustomobject]@{ pid = $key; start_utc = $known[$key] } })
    snapshot_at = (Get-Date).ToString('o')
    note = 'PID -> StartTime captured from Get-Process while the harness was running; CommandLine recorded for descendants only'
} | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $PidTree -Encoding UTF8

[pscustomobject]@{
    timed_out = $timedOut
    harness_exit_code = $harnessExit
    evidence_insufficient = $evidenceInsufficient
    timing = [pscustomobject]@{
        launch_elapsed_ms = $launchElapsedMs
        run_elapsed_ms = $runElapsedMs
        wait_elapsed_ms = $waitElapsedMs
        cleanup_elapsed_ms = $killElapsedMs
        total_elapsed_ms = [int]$outerWatch.ElapsedMilliseconds
        budget_ms = $HardLimitMs
        clock = 'System.Diagnostics.Stopwatch (monotonic)'
    }
    actions = $actions
    final_states = $finalStates
    residual_killed_after_root_exit = $residualKilled.Count
    root_killed_by_harness = $rootKilledByHarness
    note = 'A kill is performed only when the re-read StartTime equals the recorded one; a re-used PID counts as the original having exited; cleanup failure or insufficient evidence -> exit 3'
} | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $PidExit -Encoding UTF8

Add-Meta "harness_exit_code=$harnessExit"
Add-Meta "timed_out=$timedOut"
Add-Meta "observed_pids=$(@($known.Keys).Count)"
Add-Meta "residual_killed_after_root_exit=$($residualKilled.Count)"
Add-Meta "root_killed_by_harness=$rootKilledByHarness"
Add-Meta "elapsed_ms_total=$([int]$outerWatch.ElapsedMilliseconds)"
Add-Meta "elapsed_ms_run=$runElapsedMs"
Add-Meta "elapsed_ms_cleanup=$killElapsedMs"

# ---- 环境跳过判定（必须在配对之前） ----
# 被测脚本在环境不满足时（例如 Runtime 解释器没有 HALCON 绑定）只写一条 SKIP 并以
# 0 退出，此时 `guard-tree.json` 根本不会生成，自动配对必然失败。若照常把配对失败
# 记成「证据不足 + exit 3」，就把一次环境跳过伪装成了失败轮，与本脚本用 exit 2
# 表示「环境不满足」的约定也冲突。这里先读 evidence.json 把这种轮次认出来。
$EnvironmentSkip = $false
$EvidenceFile = Join-Path $Workdir 'evidence.json'
if (Test-Path -LiteralPath $EvidenceFile) {
    try {
        $evidencePayload = Get-Content -LiteralPath $EvidenceFile -Raw -Encoding UTF8 | ConvertFrom-Json
        $results = @($evidencePayload.results)
        if ($results.Count -gt 0) {
            $nonSkip = @($results | Where-Object { $_.status -ne 'SKIP' })
            $EnvironmentSkip = ($nonSkip.Count -eq 0)
        }
    } catch {
        Add-Meta "evidence_read_error=$($_.Exception.Message)"
    }
}
Add-Meta "environment_skip=$EnvironmentSkip"

# ---- 自动配对（只读两份 JSON，不启动任何被测进程） ----
# 三方配对（归属 PID + 脚本内守卫快照 + 本脚本的 pid-exit.json）是「整棵树退出」
# 的最终判据，而 pid-exit.json 只有在被测脚本退出后才存在——所以必须由本脚本在
# 收尾时自动跑一次，不能只写一条命令让人记得手动执行（漏做就等于少一方证据）。
$PairExit = -1
$PairNote = ''
try {
    $pairArgs = '"' + $E2EScript + '" --workdir "' + $Workdir + '" --pair-outer "' + $Workdir + '"'
    $pairWatch = [System.Diagnostics.Stopwatch]::StartNew()
    $pairProc = Start-Process -FilePath $Python -ArgumentList $pairArgs -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $Workdir 'pair-stdout.log') `
        -RedirectStandardError (Join-Path $Workdir 'pair-stderr.log') `
        -WorkingDirectory $Workdir
    try { $null = $pairProc.Handle } catch { }
    if ($pairProc.WaitForExit(120000)) {
        try { $PairExit = [int]$pairProc.ExitCode } catch { $PairExit = -1 }
    } else {
        try { $null = $pairProc.Handle } catch { }
        [Console]::Error.WriteLine("pairing timed out; leaving it running for diagnosis")
        $PairNote = 'pairing_timeout'
    }
    Add-Meta "pairing_elapsed_ms=$([int]$pairWatch.ElapsedMilliseconds)"
} catch {
    $PairNote = "pairing_failed: $($_.Exception.Message)"
}
if ($PairNote) { Add-Meta "pairing_note=$PairNote" }

# 退出码 0 不等于配对成立：被测脚本若没走配对分支（或提前返回），仍会以 0 退出
# 却什么都不写。判据必须落到**产物**上：outer-pairing.json 存在且 ok=true。
$PairFile = Join-Path $Workdir 'outer-pairing.json'
$PairOk = $false
if (Test-Path -LiteralPath $PairFile) {
    try {
        $pairPayload = Get-Content -LiteralPath $PairFile -Raw -Encoding UTF8 | ConvertFrom-Json
        $PairOk = ($pairPayload.ok -eq $true)
        Add-Meta "pairing_guard_pids=$($pairPayload.guard_pids)"
        Add-Meta "pairing_outer_pids=$($pairPayload.outer_pids)"
        $MissingText = @($pairPayload.missing) -join '; '
        Add-Meta "pairing_missing=$MissingText"
        # 配对正常跑完但返回非 0 时，$PairNote 不会被赋值；把 missing 摘要补进来，
        # 让人读 pid-exit.json 就能看到失败原因，不必再翻 outer-pairing.json。
        if (-not $PairOk -and -not $PairNote -and $MissingText) {
            $PairNote = "pairing_missing: $MissingText"
        }
    } catch {
        $PairNote = "pairing_payload_unreadable: $($_.Exception.Message)"
        $PairOk = $false
    }
} else {
    $PairNote = 'pairing_artifact_missing'
}
if (-not $PairOk -and $PairExit -eq 0) {
    # 退出码说成功、产物说没有：按证据不足处理，不让它静默通过。
    $PairExit = 3
    $PairNote = 'exit_zero_but_artifact_missing_or_not_ok'
}
# 配对未通过即证据不足：不能让「三方只对了两方」的运行被当成成功。
# 例外：整轮都是 SKIP（环境不满足，脚本根本没跑到配对范围）——此时没有可配对的
# 对象，按「环境跳过」如实记录并保留原退出码，不伪装成失败轮。
if ($EnvironmentSkip) {
    Add-Meta 'pairing_verdict=SKIP_ENVIRONMENT'
    if (-not $PairNote) { $PairNote = 'environment_skip_no_guard_tree' }
    $PairExit = 0
} elseif ($PairExit -ne 0) {
    $evidenceInsufficient = $true
    Add-Meta 'pairing_verdict=EVIDENCE_INSUFFICIENT'
} else {
    Add-Meta 'pairing_verdict=OK'
}

# 把配对结论写回 pid-exit.json：该文件先于配对写出，若只改内存里的标志，
# 落盘证据会显示 evidence_insufficient=false 而进程以 3 退出，结论自相矛盾。
# 只做**追加字段 + 汇总标志**，不修改任何已记录的 PID 与动作。
$PairVerdict = if ($EnvironmentSkip) { 'SKIP_ENVIRONMENT' }
               elseif ($PairExit -eq 0) { 'OK' }
               else { 'EVIDENCE_INSUFFICIENT' }
try {
    $exitPayload = Get-Content -LiteralPath $PidExit -Raw -Encoding UTF8 | ConvertFrom-Json
    $exitPayload | Add-Member -NotePropertyName pairing -NotePropertyValue ([pscustomobject]@{
        exit_code = $PairExit
        verdict = $PairVerdict
        note = $PairNote
        source = (Join-Path $Workdir 'outer-pairing.json')
    }) -Force
    $exitPayload.evidence_insufficient = $evidenceInsufficient
    $exitPayload | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $PidExit -Encoding UTF8
} catch {
    Add-Meta "pairing_writeback_error=$($_.Exception.Message)"
    $evidenceInsufficient = $true
    $PairVerdict = 'EVIDENCE_INSUFFICIENT'
}

# 最终生效退出码必须回写 meta：配对阶段会把它从「脚本退出码」改成 3，
# 若 meta 仍写配对前的值，人读证据与机器证据会得出相反结论。
$EffectiveExit = if ($evidenceInsufficient) { 3 } else { $exitCode }
Add-Meta "evidence_insufficient=$evidenceInsufficient"
Add-Meta "pairing_verdict_final=$PairVerdict"
Add-Meta "pairing_exit_code_final=$PairExit"
Add-Meta "finished_at=$((Get-Date).ToString('o'))"
Add-Meta "exit_code=$EffectiveExit"

exit $EffectiveExit
