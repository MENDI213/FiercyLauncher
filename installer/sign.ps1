# Подписывает файлы сертификатом из секретов CI (PFX в base64). Используется и Inno Setup (SignTool).
param([Parameter(Mandatory = $true)][string[]]$Files)
$ErrorActionPreference = "Stop"
if (-not $env:CODE_SIGN_PFX_BASE64) { Write-Host "Сертификат не задан — подпись пропущена."; exit 0 }
$pfx = Join-Path $env:RUNNER_TEMP "fiercy-sign.pfx"
if (-not $env:RUNNER_TEMP) { $pfx = Join-Path $env:TEMP "fiercy-sign.pfx" }
[IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($env:CODE_SIGN_PFX_BASE64))
try {
  $signtool = (Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" | Sort-Object FullName -Descending | Select-Object -First 1).FullName
  foreach ($file in $Files) {
    & $signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /f $pfx /p $env:CODE_SIGN_PFX_PASSWORD /d "FiercyLauncher" $file
    if ($LASTEXITCODE -ne 0) { throw "signtool завершился с кодом $LASTEXITCODE для $file" }
  }
} finally { Remove-Item -Force $pfx -ErrorAction SilentlyContinue }
