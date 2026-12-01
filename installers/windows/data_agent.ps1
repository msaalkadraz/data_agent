$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
if (-not (Test-Path ".venv\Scripts\data_agent.exe")) {
    & "$Root\install_windows.bat"
    exit $LASTEXITCODE
}
& "$Root\.venv\Scripts\data_agent.exe" @args
