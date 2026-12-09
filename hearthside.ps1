# Hearthside's one entry point on Windows. Commands: start (default), stop, check — her page opens at
# http://localhost:53000. Same contract as hearthside.sh: find the interpreter the setup made, then run
# `python -X utf8 -m hearthside` with every argument untouched.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Resolve-VenvPython([string] $candidate) {
    if (-not $candidate) { return "" }
    $path = $candidate -replace '/', '\'
    if (-not [System.IO.Path]::IsPathRooted($path)) { $path = Join-Path $Root $path }
    if (Test-Path $path) { return $path }
    # A settings.json written on Linux names bin/python; a Windows setup names Scripts\python.exe.
    $venv = Split-Path -Parent (Split-Path -Parent $path)
    if ($path -like '*\Scripts\python.exe') { $other = Join-Path $venv 'bin\python' }
    elseif ($path -like '*\bin\python') { $other = Join-Path $venv 'Scripts\python.exe' }
    else { return $path }
    if (Test-Path $other) { return $other }
    return $path
}

$python = Join-Path $Root 'envs\app\Scripts\python.exe'
if ($env:HEARTHSIDE_PYTHON) {
    $python = Resolve-VenvPython $env:HEARTHSIDE_PYTHON
} else {
    $settings = Join-Path $Root 'config\settings.json'
    if (Test-Path $settings) {
        try {
            $cfg = Get-Content -Raw -Encoding UTF8 $settings | ConvertFrom-Json
            if ($cfg.app_python) { $python = Resolve-VenvPython ([string]$cfg.app_python) }
        } catch {
            # an unreadable settings.json is the launcher's own error to report, with its own message
        }
    }
}

if (-not (Test-Path $python)) {
    Write-Error "Hearthside is not set up yet ($python not found): run  python -m scripts.install  first"
    exit 1
}

& $python -X utf8 -m hearthside @args
exit $LASTEXITCODE
