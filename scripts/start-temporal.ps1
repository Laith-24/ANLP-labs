$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$serviceRoot = Join-Path $projectRoot '.tools/temporal'
if (-not (Test-Path -LiteralPath (Join-Path $serviceRoot 'temporal.exe'))) {
    throw 'Run .venv/Scripts/python.exe -m lab4.setup_service first.'
}
Push-Location $serviceRoot
try {
    & '.\temporal.exe' server start-dev --ip 127.0.0.1 --db-filename lab4-dev.sqlite
} finally {
    Pop-Location
}
