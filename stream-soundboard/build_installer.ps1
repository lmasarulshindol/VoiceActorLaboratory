[CmdletBinding()]
param(
    [string]$Makensis,
    [string]$VbCableZip,
    [string]$VbCableSha256,
    [switch]$SkipAppBuild
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not $Makensis) {
    $cmd = Get-Command makensis.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Makensis = $cmd.Source }
    else { $Makensis = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'NSIS\makensis.exe' }
}
if (-not (Test-Path -LiteralPath $Makensis -PathType Leaf)) { throw 'Install NSIS 3.x or pass -Makensis.' }
if (-not $SkipAppBuild) {
    & "$PSScriptRoot\build_exe.ps1"
    if ($LASTEXITCODE -ne 0) { throw 'App build failed.' }
}
$app = Join-Path $PSScriptRoot 'dist\StreamSoundboard'
if (!(Test-Path "$app\StreamSoundboard.exe") -or !(Test-Path "$app\_internal" -PathType Container)) {
    throw 'Expected PyInstaller onedir distribution not found.'
}
$outDir = Join-Path $PSScriptRoot 'dist\installer'
New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$stage = $null
try {
    $kind = 'preview'
    $extra = @()
    if ($VbCableZip) {
        if ($VbCableSha256 -notmatch '^[0-9a-fA-F]{64}$') { throw 'Supply the independently verified official ZIP SHA256.' }
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $VbCableZip).Hash
        if ($actual -ne $VbCableSha256) { throw 'VB-CABLE ZIP SHA256 mismatch.' }
        if ([IO.Path]::GetFileName($VbCableZip) -notmatch '^VBCABLE_Driver_Pack\d+\.zip$') { throw 'Only the official standard VB-CABLE ZIP is allowed.' }
        $stage = Join-Path ([IO.Path]::GetTempPath()) ('ssb-vbcable-' + [guid]::NewGuid().ToString('N'))
        Expand-Archive -LiteralPath $VbCableZip -DestinationPath $stage
        $setup = Join-Path $stage 'VBCABLE_Setup_x64.exe'
        if (!(Test-Path -LiteralPath $setup -PathType Leaf)) { throw 'Unexpected official archive layout.' }
        $signature = Get-AuthenticodeSignature -FilePath $setup
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '(?i)VB.Audio|Vincent Burel') {
            throw "VB-CABLE installer signature not verified: $($signature.Status). Review vendor package before bundling."
        }
        $extra += "/DVBCABLE_DIR=$stage"
        $kind = 'vbcable-preview'
    } elseif ($VbCableSha256) {
        throw '-VbCableSha256 requires -VbCableZip.'
    }
    $output = Join-Path $outDir "StreamSoundboard_Setup_2.0.0_x64_$kind.exe"
    Remove-Item -LiteralPath $output -Force -ErrorAction SilentlyContinue
    Push-Location (Join-Path $PSScriptRoot 'installer')
    try {
        & $Makensis "/INPUTCHARSET" "UTF8" "/DAPP_DIR=$app" "/DOUTPUT_FILE=$output" @extra 'StreamSoundboard.nsi'
        if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $output)) { throw 'NSIS compilation failed.' }
    } finally { Pop-Location }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $output).Hash.ToLowerInvariant()
    "$hash  $([IO.Path]::GetFileName($output))" | Set-Content -LiteralPath "$output.sha256" -Encoding ascii
    Write-Host "Installer: $output"
} finally {
    if ($stage -and (Test-Path -LiteralPath $stage)) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
