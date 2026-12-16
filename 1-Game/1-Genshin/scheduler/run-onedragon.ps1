# Daily BetterGI one-dragon launcher (registered as scheduled task "BetterGI Daily OneDragon").
# Uses the one-dragon config currently selected in BetterGI.
$ErrorActionPreference = 'Continue'
$log = Join-Path $PSScriptRoot 'schedule.log'
function Log($m) { Add-Content -Path $log -Value ("{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $m) }

# Genshin already open -> someone is playing; don't interrupt.
if (Get-Process -Name YuanShen, GenshinImpact -ErrorAction SilentlyContinue) {
    Log 'Genshin is already running; skipped.'
    exit 0
}

# Only one screen automation at a time: if the War3 bot (w3bot, control server on 127.0.0.1:8765)
# is in a game, wait for it to finish (up to 90 min) instead of fighting it for the mouse.
function Get-W3BotState {
    try {
        $c = New-Object Net.Sockets.TcpClient('127.0.0.1', 8765)
        $s = $c.GetStream(); $s.ReadTimeout = 10000
        $w = New-Object IO.StreamWriter($s); $w.WriteLine('{"cmd":"bot","action":"status"}'); $w.Flush()
        $r = (New-Object IO.StreamReader($s)).ReadLine(); $c.Close()
        return ($r | ConvertFrom-Json).status.state
    } catch { return $null }   # server not running = no bot
}
$deadline = (Get-Date).AddMinutes(90)
$state = Get-W3BotState
if ($state -match '^(setup|playing|paused)') {
    Log "w3bot is busy ($state); waiting for it to finish."
    while (($state = Get-W3BotState) -match '^(setup|playing|paused)' -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 60
    }
    if ($state -match '^(setup|playing|paused)') { Log "w3bot still busy after 90 min ($state); skipped."; exit 0 }
    Log "w3bot finished ($state)."
}

# A running BetterGI ignores a forwarded startOneDragon (it only shows its window),
# so close the idle instance and start fresh.
$bgi = Get-Process -Name BetterGI -ErrorAction SilentlyContinue
if ($bgi) {
    Log ("Stopping idle BetterGI (PID {0})." -f ($bgi.Id -join ','))
    $bgi | Stop-Process -Force
    $bgi | Wait-Process -Timeout 20 -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
}

# Lenovo App Store pops up in front of the game; BetterGI then pauses and fails its current step
# (2026-12-11: 90 s into the run, no Condensed Resin crafted). Closed before and during the run.
# Only the store window's process is stopped, not Lenovo's services.
function Close-PopupApps {
    $p = Get-Process -Name LenovoAppStore -ErrorAction SilentlyContinue
    if (-not $p) { return }
    try {
        $p | Stop-Process -Force -ErrorAction Stop
        Log ("Closed Lenovo App Store (PID {0})." -f ($p.Id -join ','))
    } catch { Log "Could not close Lenovo App Store: $($_.Exception.Message)" }
}
Close-PopupApps

# A new game version must be installed first, or the game quits at login (update-game.ps1).
try {
    . (Join-Path $PSScriptRoot 'update-game.ps1')
    Update-GenshinIfNeeded | Out-Null
} catch { Log "Game update check failed: $($_.Exception.Message)" }
Close-PopupApps

# Run silently: system volume to the minimum (0%); the old level comes back when the run is over.
# A failure here must not stop the run.
$before = $null
try {
    . (Join-Path $PSScriptRoot 'system-volume.ps1')
    $before = Get-SystemVolume
    Set-SystemVolume 0
    Log "System volume $before% -> $(Get-SystemVolume)%."
} catch { Log "Could not set the system volume: $($_.Exception.Message)" }

# Wait until the one-dragon run is over: BetterGI logs that one-dragon finished, the game was opened
# and is closed again (the routine ends with "close game"), or BetterGI exits. Gives up after $TimeoutMin.
function Wait-OneDragonDone([string]$LogFile, [int]$FromLine, [int]$TimeoutMin = 180, [int]$PollSec = 10) {
    $deadline = (Get-Date).AddMinutes($TimeoutMin)
    $sawGame = $false
    while ((Get-Date) -lt $deadline) {
        Close-PopupApps
        if (Test-Path $LogFile) {
            $new = @(Get-Content $LogFile -Encoding UTF8) | Select-Object -Skip $FromLine
            if ($new | Select-String -SimpleMatch '一条龙和配置组任务结束') { return 'one-dragon finished' }
        }
        $game = [bool](Get-Process -Name YuanShen, GenshinImpact -ErrorAction SilentlyContinue)
        if ($game) { $sawGame = $true }
        elseif ($sawGame) { return 'game closed' }
        if (-not (Get-Process -Name BetterGI -ErrorAction SilentlyContinue)) { return 'BetterGI exited' }
        Start-Sleep -Seconds $PollSec
    }
    return "timeout after $TimeoutMin min"
}

function Restore-Volume {
    if ($null -eq $before) { return }
    try {
        $now = Get-SystemVolume
        if ($now -eq 0) { Set-SystemVolume $before; Log "System volume restored to $(Get-SystemVolume)%." }
        else { Log "System volume is $now% (changed during the run); left as is." }
    } catch { Log "Could not restore the system volume: $($_.Exception.Message)" }
}

$bgiLog = 'E:\BetterGI\log\better-genshin-impact{0:yyyyMMdd}.log' -f (Get-Date)
$fromLine = if (Test-Path $bgiLog) { @(Get-Content $bgiLog -Encoding UTF8).Count } else { 0 }

try {
    Start-Process -FilePath 'E:\BetterGI\BetterGI.exe' -ArgumentList 'startOneDragon' -WorkingDirectory 'E:\BetterGI'
    Log 'Started BetterGI startOneDragon.'
    Start-Sleep -Seconds 20                      # let BetterGI start before checking on it
    Log ("Run over: {0}." -f (Wait-OneDragonDone $bgiLog $fromLine))
} finally {
    Restore-Volume
}
