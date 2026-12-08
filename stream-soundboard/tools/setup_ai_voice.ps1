# Windows user-space setup for the experimental voice lab.
[CmdletBinding()]
param(
    [string]$Root = (Join-Path $env:LOCALAPPDATA 'StreamSoundboard\AI'),
    [ValidateSet('LLVC','MeanVC2','Beatrice','RVC')][string[]]$Engine = @('LLVC','MeanVC2','Beatrice','RVC'),
    [switch]$PlanOnly,
    [switch]$DownloadModels,
    [switch]$OpenManualPages
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Root = [IO.Path]::GetFullPath($Root)
$manual = [ordered]@{
    Beatrice = 'https://prj-beatrice.com/'
    RVC = 'https://huggingface.co/wok000/vcclient000/tree/main'
    MeanVC2Speaker = 'https://drive.google.com/file/d/1-aE1NfzpRCLxA4GUxX9ITI3F9LlbtEGP/view'
    LLVC = 'https://huggingface.co/KoeAI/llvc_models/tree/main'
}
$urls = @{
    LLVC = 'https://github.com/KoeAI/LLVC.git'
    MeanVC2 = 'https://github.com/ASLP-lab/MeanVC2.git'
}
$plan = [ordered]@{
    root = $Root
    engines = @($Engine)
    python = '3.11 x64 (py launcher)'
    torch = '2.5.1 CPU / isolated environments'
    model_download = [bool]$DownloadModels
    manual = $manual
    note = 'No driver installation, administrator elevation, model execution or live mixer changes.'
}
if ($PlanOnly) {
    $plan | ConvertTo-Json -Depth 5
    return
}
if ($env:OS -ne 'Windows_NT') { throw 'This setup targets Windows.' }

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Executable" }
}
function Get-Checkout {
    param([string]$Name)
    $path = Join-Path $Root $Name
    if (-not (Test-Path -LiteralPath $path)) {
        Invoke-Checked 'git' @('clone','--depth','1',$urls[$Name],$path)
    } else {
        if (-not (Test-Path -LiteralPath (Join-Path $path '.git'))) {
            throw "Existing directory is not a Git checkout: $path"
        }
        $origin = (& git -C $path remote get-url origin | Out-String).Trim()
        if ($LASTEXITCODE -ne 0 -or $origin -ne $urls[$Name]) {
            throw "Unexpected checkout origin: $path"
        }
    }
    return $path
}
function Get-Environment {
    param([string]$Path)
    $venv = Join-Path $Path '.venv'
    $python = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        Invoke-Checked 'py' @('-3.11','-m','venv',$venv)
    }
    Invoke-Checked $python @('-c','import struct,sys; assert sys.version_info[:2] == (3,11) and struct.calcsize("P")==8')
    Invoke-Checked $python @('-m','pip','install','--disable-pip-version-check','torch==2.5.1','torchaudio==2.5.1','--index-url','https://download.pytorch.org/whl/cpu')
    return $python
}
function Save-Download {
    param([string]$Url,[string]$Destination,[string]$ExpectedHash)
    if (Test-Path -LiteralPath $Destination) {
        if ((Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash -ne $ExpectedHash) {
            throw "Existing model hash mismatch: $Destination"
        }
        return
    }
    $parent = Split-Path -Parent $Destination
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    $temp = "$Destination.partial"
    try {
        Invoke-WebRequest -Uri $Url -OutFile $temp -UseBasicParsing
        if ((Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash -ne $ExpectedHash) {
            throw 'Downloaded model hash mismatch.'
        }
        Move-Item -LiteralPath $temp -Destination $Destination
    } finally {
        if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
    }
}
function Install-Engine {
    param([string]$Name)
    $path = Get-Checkout $Name
    $python = Get-Environment $path
    if ($Name -eq 'LLVC') {
        Invoke-Checked $python @('-m','pip','install','-r',(Join-Path $path 'requirements.txt'))
        $checkpoint = Join-Path $path 'llvc_models\models\checkpoints\llvc\G_500000.pth'
        if ($DownloadModels) {
            # Query the exact repository path for the LFS SHA256 before downloading.
            $base = 'https://huggingface.co'
            $info = Invoke-RestMethod -Uri "$base/api/models/KoeAI/llvc_models/tree/main/models/checkpoints/llvc"
            $entry = @($info | Where-Object { $_.path -eq 'models/checkpoints/llvc/G_500000.pth' })
            if ($entry.Count -ne 1 -or $entry[0].lfs.oid -notmatch '^[0-9a-fA-F]{64}$') {
                throw 'Cannot obtain official LLVC LFS checksum; use manual download.'
            }
            Save-Download "$base/KoeAI/llvc_models/resolve/main/models/checkpoints/llvc/G_500000.pth" $checkpoint $entry[0].lfs.oid
        }
        return [ordered]@{enabled=$false;repo=$path;python=$python;checkpoint=$checkpoint;config=(Join-Path $path 'experiments\llvc\config.json');model_label='LLVC published checkpoint; verify terms and compatibility'}
    }
    # Inference dependencies only; upstream full training/evaluation requirements
    # include fairseq/pyworld, which can fail on Windows. Do not install them by default.
    Invoke-Checked $python @('-m','pip','install','numpy>=1.26,<2.1','soundfile>=0.12','librosa>=0.10','scipy>=1.11','einops==0.8.0','x-transformers==2.2.11','torchdiffeq==0.2.5','safetensors','PyYAML','huggingface-hub>=0.25','tqdm','sounddevice','omegaconf','soxr')
    if ($DownloadModels) {
        Push-Location $path
        try { Invoke-Checked $python @('initialization.py','--task','train_40ms') }
        finally { Pop-Location }
    }
    return [ordered]@{enabled=$false;repo=$path;python=$python;target_wav=(Join-Path $Root 'reference.wav');model_label='MeanVC2 40ms; authorized reference required'}
}

New-Item -ItemType Directory -Path $Root -Force | Out-Null
$config = [ordered]@{}
$status = [ordered]@{}
foreach ($name in @('LLVC','MeanVC2')) {
    if ($Engine -notcontains $name) { continue }
    try {
        $config[$name.ToLowerInvariant()] = Install-Engine $name
        $status[$name] = 'environment_prepared_unverified'
    } catch {
        $status[$name] = "failed: $($_.Exception.Message)"
        Write-Warning "$name setup failed: $($_.Exception.Message)"
    }
}
if ($Engine -contains 'Beatrice') {
    $config['beatrice'] = [ordered]@{enabled=$false;transport='vst3';plugin=(Join-Path $Root 'Beatrice\Beatrice.vst3');parameters=@{};model_label='authorized model'}
    $status['Beatrice'] = 'manual_download_and_host_configuration_required'
}
if ($Engine -contains 'RVC') {
    $config['rvc'] = [ordered]@{enabled=$false;transport='rest';url='http://127.0.0.1:18888/test';rate=48000;block_frames=4800;model_label='authorized RVC model'}
    $status['RVC'] = 'manual_download_and_host_configuration_required'
}
$target = Join-Path $Root 'lab.json'
if (Test-Path -LiteralPath $target) { $target = Join-Path $Root 'lab.generated.json' }
$config | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $target -Encoding UTF8
$report = [ordered]@{status=$status;config=$target;manual=$manual;note='Paths and installations are not verified AI inference. All engines remain disabled until configured.'}
$report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $Root 'setup-report.json') -Encoding UTF8
$report | ConvertTo-Json -Depth 8
if ($OpenManualPages) {
    if ($Engine -contains 'Beatrice') { Start-Process $manual.Beatrice }
    if ($Engine -contains 'RVC') { Start-Process $manual.RVC }
    if ($Engine -contains 'MeanVC2') { Start-Process $manual.MeanVC2Speaker }
    if (($Engine -contains 'LLVC') -and -not $DownloadModels) { Start-Process $manual.LLVC }
}
if (@($status.Values | Where-Object { $_ -like 'failed:*' }).Count) { exit 1 }
