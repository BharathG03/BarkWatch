# Installs BarkWatch as a Windows service that starts at boot.
# Run from an administrator PowerShell, in the project folder, after creating config.yaml:
#   powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1
#Requires -RunAsAdministrator
$ErrorActionPreference = "Stop"

$project = Split-Path $PSScriptRoot -Parent
$python = Join-Path $project ".venv\Scripts\python.exe"
$config = Join-Path $project "config.yaml"
$name = "BarkWatch"

function Invoke-Checked {
    & $args[0] $args[1..($args.Length - 1)]
    if ($LASTEXITCODE -ne 0) { throw "Failed: $args" }
}

if (-not (Test-Path $config)) { throw "Create config.yaml first (copy config.example.yaml)." }
if (Select-String -Path $config -Pattern '^\s*data_dir:\s*["'']?~' -Quiet) {
    throw "Set data_dir to a full path such as C:/BarkWatch. A service has a different home folder."
}
if (-not (Get-Command nssm -ErrorAction SilentlyContinue)) {
    throw "Install NSSM first: winget install NSSM.NSSM, then open a new PowerShell window."
}
if (-not (Test-Path $python)) { Invoke-Checked py -3 -m venv (Join-Path $project ".venv") }
Invoke-Checked $python -m pip install --quiet $project

if (Get-Service $name -ErrorAction SilentlyContinue) {
    Stop-Service $name
    Invoke-Checked nssm remove $name confirm
}
$logs = Join-Path $project "logs"
New-Item -ItemType Directory -Force $logs | Out-Null
$log = Join-Path $logs "barkwatch.log"
Invoke-Checked nssm install $name $python "-m barkwatch -c `"$config`" run"
Invoke-Checked nssm set $name AppDirectory $project
Invoke-Checked nssm set $name AppStdout $log
Invoke-Checked nssm set $name AppStderr $log
Invoke-Checked nssm set $name AppRotateFiles 1
Invoke-Checked nssm set $name AppRotateBytes 5000000
# Ctrl+C lets it save the open clip before it stops.
Invoke-Checked nssm set $name AppStopMethodConsole 30000
Invoke-Checked nssm set $name AppRestartDelay 5000
Invoke-Checked nssm set $name Start SERVICE_DELAYED_AUTO_START

# Never sleep while plugged in.
Invoke-Checked powercfg /change standby-timeout-ac 0
Invoke-Checked powercfg /change hibernate-timeout-ac 0

Start-Service $name
Start-Sleep 10
Get-Service $name
Get-Content $log -Tail 20 -ErrorAction SilentlyContinue
