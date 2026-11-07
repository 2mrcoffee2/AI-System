param(
    [string]$TaskName = 'Agent-OS Panel',
    [int]$Port = 8765
)

$ErrorActionPreference = 'Stop'
$panelScript = (Resolve-Path (Join-Path $PSScriptRoot 'start-panel.ps1')).Path
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$panelScript`" -Port $Port"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Description 'Локальная панель Agent-OS в WSL' -Force
Write-Host "Панель будет запускаться при входе. Проверка: wsl -d Ubuntu-24.04 --exec bash -lc 'cd ~/agent-os && source .venv/bin/activate && agentos health --port $Port'"
