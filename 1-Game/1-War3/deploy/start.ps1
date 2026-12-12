# Start (or restart) the w3bot control server in the logged-on user's desktop session.
# Run on the PC, e.g. over SSH:  powershell -NoProfile -ExecutionPolicy Bypass -File w3bot\deploy\start.ps1
$ErrorActionPreference = "Stop"
$root = Join-Path $env:USERPROFILE "w3bot"
$pyw = "$env:USERPROFILE\AppData\Local\Programs\Python\Python311\pythonw.exe"

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like "*w3bot*server.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

$a = New-ScheduledTaskAction -Execute $pyw -Argument "`"$root\w3bot\server.py`"" -WorkingDirectory "$root\w3bot"
$p = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Highest
$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 12) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName w3bot-server -Action $a -Principal $p -Settings $s -Force | Out-Null
Start-ScheduledTask -TaskName w3bot-server
Start-Sleep 2
& "$env:USERPROFILE\AppData\Local\Programs\Python\Python311\python.exe" "$root\w3bot\ctl.py" info
