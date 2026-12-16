# Genshin game update through the miHoYo Launcher (HYP), unattended.
#
# On a version day the game server stops accepting the old client: the game shows a notice at login, BetterGI
# confirms it and the game quits (2026-12-16: 7.2.0 vs 7.3.0, both daily runs ended after 30 s). So before a
# run, the version in the game folder is compared with the one the launcher's own API reports, and if it is
# older the launcher is opened and its "更新游戏" (Update game) button is clicked. Then this waits until the
# game folder reports the new version and closes the launcher.
#
# Dot-sourced by run-onedragon.ps1 (Update-GenshinIfNeeded), or run on its own by the scheduled task
# "BetterGI Game Update" (the widget's Update button). Must run in the signed-in desktop session (the task
# uses the same account and "Interactive" logon as the daily task), because it clicks in the launcher window.

$GameConfig = 'D:\Program Files (x86)\Genshin\Genshin Impact\Genshin Impact Game\config.ini'
$Launcher   = 'D:\Program Files\miHoYo Launcher\launcher.exe'
$BranchApi  = 'https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getGameBranches?launcher_id=jGHBHlcOq1'
$GameBiz    = 'hk4e_cn'
# The Update button, as a fraction of the launcher window (measured 2026-12-16 on the 1282x721 window).
# It is yellow while it says Update (or Start game); once a download runs it turns into a dark Pause button.
$ButtonX = 0.828; $ButtonY = 0.878; $FillX = 0.80      # FillX: a point on the button away from its text

if (-not (Get-Command Log -ErrorAction SilentlyContinue)) {
    $log = Join-Path $PSScriptRoot 'schedule.log'
    function Log($m) { Add-Content -Path $log -Value ("{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $m) }
}

Add-Type @"
using System; using System.Runtime.InteropServices;
public static class HypUi {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, UIntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
  [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int a, out RECT r, int s);
}
"@
[HypUi]::SetProcessDPIAware() | Out-Null

function Get-LocalGameVersion {
    $line = Get-Content $GameConfig -ErrorAction SilentlyContinue | Where-Object { $_ -like 'game_version=*' } | Select-Object -First 1
    if ($line) { return $line.Substring(13).Trim() } else { return $null }
}

function Get-LatestGameVersion {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $r = Invoke-RestMethod -Uri $BranchApi -TimeoutSec 20
        return ($r.data.game_branches | Where-Object { $_.game.biz -eq $GameBiz }).main.tag
    } catch { return $null }
}

Add-Type -AssemblyName System.Drawing

function Get-HypWindow {
    Get-Process -Name HYP -ErrorAction SilentlyContinue | Where-Object MainWindowHandle -ne 0 | Select-Object -First 1
}

# Brings the launcher to the front; returns its visible frame (no shadow), or $null.
function Show-Launcher {
    $p = Get-HypWindow
    if (-not $p) { return $null }
    [HypUi]::ShowWindow($p.MainWindowHandle, 9) | Out-Null       # restore if minimised
    [HypUi]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
    Start-Sleep -Milliseconds 800
    $r = New-Object HypUi+RECT
    [HypUi]::DwmGetWindowAttribute($p.MainWindowHandle, 9, [ref]$r, 16) | Out-Null
    return $r
}

# $true if the big button is yellow (Update / Start game), $false if not (Pause while downloading), $null if unknown.
function Test-ButtonYellow {
    $r = Show-Launcher
    if (-not $r) { return $null }
    try {
        $x = [int]($r.L + ($r.R - $r.L) * $FillX); $y = [int]($r.T + ($r.B - $r.T) * $ButtonY)
        $bmp = New-Object Drawing.Bitmap 1, 1
        [Drawing.Graphics]::FromImage($bmp).CopyFromScreen($x, $y, 0, 0, (New-Object Drawing.Size 1, 1))
        $c = $bmp.GetPixel(0, 0)
        return ($c.R -gt 200 -and $c.G -gt 160 -and $c.B -lt 110)
    } catch { return $null }                                  # e.g. the screen is locked
}

# Progress for the widget: hovering the button shows a panel like "下载中 / 48.90% 剩余时间: 00:23:57" or
# "校验并修复 / 34.06% (50.06GB/146.97GB)". It is read with Windows' own text recognition (OCR): the
# Chinese recognizer for the stage name, the English one for the numbers (the Chinese one garbles digits).
# Panel area as a fraction of the launcher window (measured 2026-12-16).
$ProgressFile = Join-Path $PSScriptRoot 'update-progress.txt'
$PanelX = 0.710; $PanelY = 0.577; $PanelW = 0.242; $PanelH = 0.250

function Read-ScreenText([int]$x, [int]$y, [int]$w, [int]$h, [string]$lang) {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
    function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
    $src = New-Object Drawing.Bitmap $w, $h
    [Drawing.Graphics]::FromImage($src).CopyFromScreen($x, $y, 0, 0, $src.Size)
    $path = Join-Path $env:TEMP 'bgi-update-ocr.png'
    (New-Object Drawing.Bitmap $src, ($w * 2), ($h * 2)).Save($path, [Drawing.Imaging.ImageFormat]::Png)
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language $lang))
        if (-not $engine) { return '' }
        $r = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
        return (($r.Lines | ForEach-Object { $_.Text }) -join ' ')
    } finally { $stream.Dispose() }
}

# Returns @{Stage; Percent; Left} or $null. Stage: download / install / verify / '' (unknown).
function Read-UpdateProgress {
    try {
        $r = Show-Launcher
        if (-not $r) { return $null }
        $W = $r.R - $r.L; $H = $r.B - $r.T
        [HypUi]::SetCursorPos([int]($r.L + $W * $ButtonX), [int]($r.T + $H * $ButtonY)) | Out-Null   # hover only
        Start-Sleep -Milliseconds 1500
        $x = [int]($r.L + $W * $PanelX); $y = [int]($r.T + $H * $PanelY); $w = [int]($W * $PanelW); $h = [int]($H * $PanelH)
        $en = Read-ScreenText $x $y $w $h 'en-GB'
        $zh = (Read-ScreenText $x $y $w $h 'zh-Hans-CN') -replace '\s', ''
        [HypUi]::SetCursorPos([int]($r.L + $W * 0.5), [int]($r.T + $H * 0.3)) | Out-Null           # off the button
        $stage = if ($zh -match '下载') { 'download' } elseif ($zh -match '安装|解压|更新中') { 'install' } elseif ($zh -match '校|验|修复') { 'verify' } else { '' }
        $pct = if ($en -match '(\d{1,3}(?:\.\d+)?)\s*%') { [double]$Matches[1] } else { $null }
        if ($null -ne $pct -and $pct -gt 100) { $pct = $null }
        $left = if ($en -match '(\d{1,2}):(\d\d):(\d\d)') { [int]$Matches[1] * 3600 + [int]$Matches[2] * 60 + [int]$Matches[3] } else { $null }
        if (-not $stage -and $null -eq $pct) { return $null }
        return @{ Stage = $stage; Percent = $pct; Left = $left }
    } catch { return $null }
}

function Click-UpdateButton {
    $r = Show-Launcher
    if (-not $r) { return $false }
    $x = [int]($r.L + ($r.R - $r.L) * $ButtonX); $y = [int]($r.T + ($r.B - $r.T) * $ButtonY)
    [HypUi]::SetCursorPos($x, $y) | Out-Null
    Start-Sleep -Milliseconds 200
    [HypUi]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80
    [HypUi]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
    return $true
}

function Close-Launcher {
    Get-Process -Name HYP, HYPHelper -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

# Returns 'current', 'updated', 'failed' or 'unknown' (version could not be read).
function Update-GenshinIfNeeded([int]$TimeoutMin = 150) {
    $local = Get-LocalGameVersion
    $latest = Get-LatestGameVersion
    if (-not $local -or -not $latest) { Log "Game version check failed (local '$local', latest '$latest'); not updating."; return 'unknown' }
    if ([version]$local -ge [version]$latest) { return 'current' }

    Log "Game update $local -> ${latest}: opening the launcher."
    $start = Get-Date
    if (-not (Get-HypWindow)) {
        Start-Process -FilePath $Launcher -WorkingDirectory (Split-Path $Launcher)
        for ($i = 0; $i -lt 60 -and -not (Get-HypWindow); $i++) { Start-Sleep -Seconds 2 }
        if (-not (Get-HypWindow)) { Log 'Game update failed: the launcher window did not appear.'; Close-Launcher; return 'failed' }
        Start-Sleep -Seconds 15                      # let it load and check the version
    }

    # A yellow button means Update: click it, and the button turns into a dark Pause button once the download
    # runs. Not yellow from the start means a download is already running (started by hand): don't click,
    # that would pause it. One retry.
    $yellow = Test-ButtonYellow
    if ($null -eq $yellow) { Log 'Game update failed: could not read the launcher window (screen locked?).'; Close-Launcher; return 'failed' }
    if (-not $yellow) { Log 'Game update already downloading in the launcher.' }
    for ($try = 1; $try -le 2 -and $yellow; $try++) {
        Click-UpdateButton | Out-Null
        Start-Sleep -Seconds 20
        if (Get-Process -Name YuanShen, GenshinImpact -ErrorAction SilentlyContinue) {
            Log 'Game update failed: the launcher started the game instead of updating.'
            Get-Process -Name YuanShen, GenshinImpact -ErrorAction SilentlyContinue | Stop-Process -Force
            Close-Launcher; return 'failed'
        }
        $yellow = Test-ButtonYellow
        if (-not $yellow) { Log 'Game update downloading.' }
    }
    if ($yellow) { Log 'Game update failed: the download did not start after clicking Update.'; Close-Launcher; return 'failed' }

    $deadline = $start.AddMinutes($TimeoutMin); $nextNote = (Get-Date).AddMinutes(10); $nextRead = Get-Date
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 20
        $now = Get-LocalGameVersion
        if ((Get-Date) -ge $nextRead -and -not ($now -and [version]$now -ge [version]$latest)) {
            $p = Read-UpdateProgress
            if ($p) { Set-Content -Path $ProgressFile -Value ("{0}|{1}|{2}|{3:yyyy-MM-ddTHH:mm:sszzz}" -f $p.Stage, $p.Percent, $p.Left, (Get-Date)) -Encoding ASCII }
            $nextRead = (Get-Date).AddSeconds(60)
        }
        if ($now -and [version]$now -ge [version]$latest) {
            Remove-Item $ProgressFile -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 20                  # let the launcher finish its own bookkeeping
            Close-Launcher
            Log ("Game updated to {0} in {1:N0} min." -f $now, ((Get-Date) - $start).TotalMinutes)
            return 'updated'
        }
        if (-not (Get-Process -Name HYP -ErrorAction SilentlyContinue)) { Log 'Game update failed: the launcher closed before the update finished.'; return 'failed' }
        if ((Get-Date) -ge $nextNote) {
            Log ("Game update in progress ({0:N0} min)." -f ((Get-Date) - $start).TotalMinutes)
            $nextNote = (Get-Date).AddMinutes(10)
        }
    }
    Log "Game update failed: not finished after $TimeoutMin min."
    Close-Launcher
    return 'failed'
}

# Run on its own (widget button / "BetterGI Game Update" task), not when dot-sourced.
if ($MyInvocation.InvocationName -ne '.') {
    if (Get-Process -Name YuanShen, GenshinImpact -ErrorAction SilentlyContinue) { Log 'Game update: Genshin is running; not updating now.'; exit 0 }
    if (Get-ScheduledTask -TaskName 'BetterGI Daily OneDragon' -ErrorAction SilentlyContinue | Where-Object State -eq 'Running') {
        Log 'Game update: the daily run is in progress; not updating now.'; exit 0
    }
    $r = Update-GenshinIfNeeded
    if ($r -eq 'current') { Log "Game update: already up to date ($(Get-LocalGameVersion))." }
}
