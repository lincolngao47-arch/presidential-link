$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 -c 'import sys; assert sys.version_info >= (3, 11), "Install Python 3.11 or newer"'
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11 or newer is required.' }
    & py -3 -m venv .venv
} else {
    & python -c 'import sys; assert sys.version_info >= (3, 11), "Install Python 3.11 or newer"'
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11 or newer is required.' }
    & python -m venv .venv
}
if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
& .\.venv\Scripts\python.exe -m pip install -e .
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
Write-Host 'Ready. Run scripts\Start-Controller.ps1, or scripts\Start-Agent.ps1 to host this computer.'

