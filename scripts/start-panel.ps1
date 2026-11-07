param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8765
)

$ErrorActionPreference = 'Stop'
Write-Host "Agent-OS: http://127.0.0.1:$Port"
& wsl.exe -d Ubuntu-24.04 --exec bash -lc "cd ~/agent-os && source .venv/bin/activate && agentos panel --port $Port"
exit $LASTEXITCODE
