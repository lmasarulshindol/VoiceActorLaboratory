# Exit 0: existing or potentially existing standard cable; 10: absent; 20: unknown.
$ErrorActionPreference = 'Stop'
try {
    # Do not use -PresentOnly: disconnected/disabled devices must not be reinstalled.
    $devices = @(Get-PnpDevice -ErrorAction Stop)
    if ($devices.Count -eq 0) { exit 20 }
    $existing = @($devices | Where-Object {
        $_.FriendlyName -match '(?i)VB[- ]Audio Virtual Cable|^CABLE (Input|Output)(\s|\(|$)' -or
        $_.InstanceId -match '(?i)VBAUDIO.*CABLE'
    })
    if ($existing.Count -gt 0) { exit 0 }
    # A driver can be staged or a phantom device can lack its friendly name.
    $drivers = @(Get-WindowsDriver -Online -All -ErrorAction Stop)
    if ($drivers | Where-Object { $_.OriginalFileName -match '(?i)vbMmeCable|vbaudio_cable' }) { exit 0 }
    exit 10
} catch {
    Write-Output $_.Exception.Message
    exit 20
}
