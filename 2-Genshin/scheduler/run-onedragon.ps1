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

# Run silently: system volume to the minimum (0%). A failure here must not stop the run.
try {
    . (Join-Path $PSScriptRoot 'system-volume.ps1')
    $before = Get-SystemVolume
    Set-SystemVolume 0
    Log "System volume $before% -> $(Get-SystemVolume)%."
} catch { Log "Could not set the system volume: $($_.Exception.Message)" }

Start-Process -FilePath 'E:\BetterGI\BetterGI.exe' -ArgumentList 'startOneDragon' -WorkingDirectory 'E:\BetterGI'
Log 'Started BetterGI startOneDragon.'
