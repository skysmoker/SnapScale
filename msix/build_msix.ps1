$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$msixDir = Join-Path $projectRoot "msix"
$layoutDir = Join-Path $msixDir "layout"
$exeSource = Join-Path $projectRoot "dist\SnapScale.exe"
$manifestSource = Join-Path $msixDir "AppxManifest.xml"
$assetsSource = Join-Path $msixDir "Assets"
$msixOut = Join-Path $msixDir "SnapScale.msix"
$pfxPath = Join-Path $msixDir "SnapScaleDev.pfx"
$cerPath = Join-Path $msixDir "SnapScaleDev.cer"
$pfxPasswordPlain = $env:SNAPSCALE_PFX_PASSWORD

if (-not $pfxPasswordPlain) {
    throw "Задайте пароль сертификата в переменной окружения SNAPSCALE_PFX_PASSWORD."
}

if (-not (Test-Path $exeSource)) {
    throw "Не найден $exeSource. Сначала соберите dist\SnapScale.exe через PyInstaller."
}

if (Test-Path $layoutDir) {
    Remove-Item $layoutDir -Recurse -Force
}
New-Item -ItemType Directory -Path $layoutDir | Out-Null

Copy-Item $exeSource -Destination (Join-Path $layoutDir "SnapScale.exe")
Copy-Item $manifestSource -Destination (Join-Path $layoutDir "AppxManifest.xml")
Copy-Item $assetsSource -Destination (Join-Path $layoutDir "Assets") -Recurse

$sdkBinRoot = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
$makeAppx = Get-ChildItem -Path $sdkBinRoot -Filter "makeappx.exe" -Recurse -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
$signTool = Get-ChildItem -Path $sdkBinRoot -Filter "signtool.exe" -Recurse -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName

if (-not $makeAppx -or -not $signTool) {
    throw "Не найдены makeappx.exe или signtool.exe в Windows Kits\10\bin. Установите Windows SDK (Build Tools)."
}

if (-not (Test-Path $pfxPath)) {
    $securePwd = ConvertTo-SecureString -String $pfxPasswordPlain -Force -AsPlainText
    $cert = New-SelfSignedCertificate `
        -Type Custom `
        -Subject "CN=SnapScale" `
        -KeyUsage DigitalSignature `
        -FriendlyName "SnapScale Dev Certificate" `
        -CertStoreLocation "Cert:\CurrentUser\My" `
        -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}CA:FALSE")

    Export-PfxCertificate -Cert $cert -FilePath $pfxPath -Password $securePwd | Out-Null
    Export-Certificate -Cert $cert -FilePath $cerPath -Force | Out-Null
    Write-Host "Создан тестовый сертификат: $pfxPath"
}

if (Test-Path $msixOut) {
    Remove-Item $msixOut -Force
}

& $makeAppx pack /d $layoutDir /p $msixOut /o
if ($LASTEXITCODE -ne 0) {
    throw "makeappx завершился с кодом $LASTEXITCODE"
}

& $signTool sign /fd SHA256 /f $pfxPath /p $pfxPasswordPlain $msixOut
if ($LASTEXITCODE -ne 0) {
    throw "signtool завершился с кодом $LASTEXITCODE"
}

Write-Host "MSIX пакет готов и подписан: $msixOut"
Write-Host "Для локальной установки сертификата (при необходимости): Cert:\CurrentUser\Root -> $cerPath"
