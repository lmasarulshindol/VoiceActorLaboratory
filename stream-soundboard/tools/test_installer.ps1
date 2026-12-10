# Exercises the packaged application only on a fresh GitHub-hosted Windows runner.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string] $Installer
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (!$IsWindows -or $env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or !$env:RUNNER_TEMP) {
    throw 'This smoke test installs into Program Files. Run it only on a clean GitHub-hosted Windows runner.'
}

$root = Join-Path $env:ProgramFiles 'StreamSoundboard'
$marker = Join-Path $root 'installed-mode.flag'
$exe = Join-Path $root 'StreamSoundboard.exe'
$uninstaller = Join-Path $root 'Uninstall.exe'
$reg = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\StreamSoundboard'
if ((Test-Path -LiteralPath $root) -or (Test-Path -LiteralPath $reg)) {
    throw 'Refusing to run on an existing installation.'
}
$setup = (Resolve-Path -LiteralPath $Installer).Path
$fixture = Join-Path $env:RUNNER_TEMP ('ssb-installer-' + [guid]::NewGuid().ToString('N'))
$env:USERPROFILE = Join-Path $fixture 'profile'
$env:LOCALAPPDATA = Join-Path $fixture 'local'
New-Item -ItemType Directory -Path $env:USERPROFILE, $env:LOCALAPPDATA -Force | Out-Null
$profileHome = Join-Path $env:LOCALAPPDATA 'StreamSoundboard'
$config = Join-Path $profileHome 'config.json'
$log = Join-Path $profileHome 'startup.log'
$legacyConfig = Join-Path $root 'config.json'
$expectedProfile = 'ci-upgrade-profile'
$expectedSlot = 'ci-slot'

function Invoke-Silent([string] $Path, [string] $Operation) {
    $process = Start-Process -FilePath $Path -ArgumentList '/S' -Wait -PassThru
    if ($process.ExitCode -ne 0) {
        throw "$Operation exited with $($process.ExitCode)."
    }
}

function Assert-Installed {
    if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Installed app is missing.' }
    if (!(Test-Path -LiteralPath $marker -PathType Leaf)) { throw 'Installed-mode marker is missing.' }
    if ((Get-ItemProperty -LiteralPath $reg).DisplayName -ne 'StreamSoundboard') {
        throw 'Uninstall registration is missing.'
    }
}

function Set-LegacyFixture([string] $ProfileName) {
    # Deliberately no window_size: only an actual application save adds one.
    $seed = @{
        schema_version = 1
        listeners = @($ProfileName)
        current_listener = $ProfileName
        mix_enabled = $true
        slots_by_listener = @{ $ProfileName = @(@{ label = $expectedSlot }) }
    }
    $seed | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $legacyConfig -Encoding utf8
}

function Get-ContentHash([string] $Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Assert-Hash([string] $Path, [string] $ExpectedHash, [string] $Failure) {
    if (!(Test-Path -LiteralPath $Path -PathType Leaf) -or (Get-ContentHash $Path) -ne $ExpectedHash) {
        throw $Failure
    }
}

function Assert-SavedProfile {
    $settings = Get-Content -LiteralPath $config -Raw | ConvertFrom-Json -AsHashtable
    if ($settings['current_listener'] -ne $expectedProfile -or
        $settings['slots_by_listener'][$expectedProfile][0]['label'] -ne $expectedSlot) {
        throw 'The migrated profile/slot is missing or was overwritten by legacy data.'
    }
    $size = $settings['window_size']
    if ($null -eq $size -or $size.Count -ne 2 -or $size[0] -le 0 -or $size[1] -le 0) {
        throw 'The packaged app did not save its window size. A migrated file alone does not prove settings persistence.'
    }
}

function Invoke-AppRoundTrip([ValidateSet('normal', 'safe')] [string] $Mode) {
    if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log }
    $app = if ($Mode -eq 'safe') {
        Start-Process -FilePath $exe -ArgumentList '--safe-startup' -PassThru
    } else {
        Start-Process -FilePath $exe -PassThru
    }
    try {
        $deadline = (Get-Date).AddSeconds(45)
        $ready = $false
        do {
            Start-Sleep -Milliseconds 300
            $app.Refresh()
            if ($app.HasExited) { throw "Application exited early ($Mode): $($app.ExitCode)." }
            $ready = (Test-Path -LiteralPath $log) -and ((Get-Content -LiteralPath $log -Raw) -match 'Startup completed\.')
        } until (($app.MainWindowTitle -eq 'Stream Soundboard' -and $app.Responding -and $ready) -or (Get-Date) -ge $deadline)

        if (!$ready -or !$app.Responding -or $app.MainWindowTitle -ne 'Stream Soundboard') {
            if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log | Out-Host }
            throw "Startup not ready ($Mode)."
        }
        for ($i = 0; $i -lt 10; $i++) {
            Start-Sleep -Milliseconds 300
            $app.Refresh()
            if ($app.HasExited -or !$app.Responding) { throw "UI not responding ($Mode)." }
        }
        # Tk's normal close handler saves the configuration; killing it never counts as a pass.
        if (!$app.CloseMainWindow() -or !$app.WaitForExit(15000)) {
            throw "Could not close the app normally ($Mode)."
        }
        if ($app.ExitCode -ne 0) { throw "Application exit failed ($Mode): $($app.ExitCode)." }
    } finally {
        if (!$app.HasExited) {
            $app.Kill()
            [void] $app.WaitForExit(5000)
        }
        $app.Dispose()
    }
}

Invoke-Silent $setup 'Install'
Assert-Installed
Set-LegacyFixture $expectedProfile
$legacyHash = Get-ContentHash $legacyConfig
if (Test-Path -LiteralPath $config) { throw 'Per-user settings fixture is not clean.' }
Invoke-AppRoundTrip 'normal'
Assert-SavedProfile
Assert-Hash $legacyConfig $legacyHash 'The app modified the Program Files original.'

# A stale, different installation-side config must not win after reinstall.
Set-LegacyFixture 'ci-stale-legacy'
$staleHash = Get-ContentHash $legacyConfig
$beforeReinstall = Get-ContentHash $config
Invoke-Silent $setup 'Reinstall'
Assert-Installed
Assert-Hash $config $beforeReinstall 'Reinstall changed the user config.'
Invoke-AppRoundTrip 'safe'
Assert-SavedProfile
Assert-Hash $legacyConfig $staleHash 'The app overwrote the stale Program Files fixture on relaunch.'

$beforeUninstall = Get-ContentHash $config
Invoke-Silent $uninstaller 'Uninstall'
$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline -and (
    (Test-Path -LiteralPath $exe) -or (Test-Path -LiteralPath $marker) -or (Test-Path -LiteralPath $reg)
)) { Start-Sleep -Milliseconds 250 }
if ((Test-Path -LiteralPath $exe) -or (Test-Path -LiteralPath $marker) -or (Test-Path -LiteralPath $reg)) {
    throw 'Uninstall did not remove the app, installed-mode marker, or registration.'
}
Assert-Hash $config $beforeUninstall 'Uninstall altered or removed the user config.'
Assert-Hash $legacyConfig $staleHash 'Uninstall altered or removed the original legacy config.'
Write-Host 'Packaged install, legacy migration, normal save, safe relaunch, and config retention verified on the CI runner.'
