param(
    [string]$Listen = '127.0.0.1',
    [int]$Port = 9417,
    [string]$Root = $env:USERPROFILE,
    [string]$Name = $env:COMPUTERNAME,
    [switch]$Pair
)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
$agentArgs = @('-m', 'presidential_link.agent', '--listen', $Listen, '--port', $Port, '--root', $Root, '--name', $Name)
if ($Pair) { $agentArgs += '--pair' }
& .\.venv\Scripts\python.exe @agentArgs

