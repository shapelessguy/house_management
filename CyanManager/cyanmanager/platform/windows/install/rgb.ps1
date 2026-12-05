# OpenRGB from winget (it asks for administrator rights itself).
$ErrorActionPreference = "Stop"
winget install --exact --id OpenRGB.OpenRGB --silent --accept-source-agreements --accept-package-agreements
if ($LASTEXITCODE -ne 0) { Write-Error "winget exited with $LASTEXITCODE"; exit $LASTEXITCODE }
