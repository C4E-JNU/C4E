param(
    [string]$AssetUrl = "https://github.com/C4E-JNU/C4E/releases/latest/download/C4EAI-Portable.zip"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "python\python.exe"

if (Test-Path -LiteralPath $python) {
    Write-Host "Portable runtime already present."
    exit 0
}

$zip = Join-Path $env:TEMP "C4EAI-Portable.zip"
$downloadOk = $false

function Expand-Runtime {
    param([string]$Archive, [string]$Destination)
    # Extract ONLY the runtime payload. Expanding the whole portable zip here
    # would overwrite the freshly cloned source tree with the older copy that
    # was packaged into the Release, silently rolling back code and the bundled
    # offline graph. Source files must always come from the repository.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zipFile = [System.IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        foreach ($entry in $zipFile.Entries) {
            $name = ($entry.FullName -replace '\\', '/')
            $isRuntime = $name.StartsWith('python/') -or $name.StartsWith('model_cache/') -or $name -eq 'C4EAI.exe'
            if (-not $isRuntime) { continue }
            $parts = $name -split '/'
            if ($parts -contains '..') { continue }  # zip-slip guard
            $target = Join-Path $Destination ($name -replace '/', [IO.Path]::DirectorySeparatorChar)
            $parent = Split-Path -Parent $target
            if (-not (Test-Path -LiteralPath $parent)) {
                New-Item -ItemType Directory -Path $parent -Force | Out-Null
            }
            if (-not [string]::IsNullOrEmpty($entry.Name)) {
                [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
            }
        }
    } finally {
        $zipFile.Dispose()
    }
}

function Download-Asset {
    param([string]$Url, [string]$OutFile)
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            Write-Host "Downloading (attempt $attempt/3): $Url"
            Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing -TimeoutSec 1800 `
                -Headers @{ "User-Agent" = "C4EAI-Bootstrap" }
            if ((Get-Item -LiteralPath $OutFile).Length -ge 50MB) { return $true }
            Write-Warning "Downloaded file is too small."
        }
        catch {
            Write-Warning "Attempt $attempt failed: $($_.Exception.Message)"
        }
        Start-Sleep -Seconds 3
    }
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            try {
                Write-Host "Retrying with curl (attempt $attempt/3)..."
                & $curl.Source -L -sS --retry 2 --retry-delay 2 --max-time 1800 -o $OutFile $Url
                if ($LASTEXITCODE -eq 0 -and (Get-Item -LiteralPath $OutFile).Length -ge 50MB) { return $true }
            }
            catch { }
            Start-Sleep -Seconds 3
        }
    }
    return $false
}

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    if (-not (Download-Asset -Url $AssetUrl -OutFile $zip)) {
        throw "Could not download the portable runtime from GitHub."
    }

    Write-Host "Extracting runtime (source files left untouched)..."
    Expand-Runtime -Archive $zip -Destination $root

    if (-not (Test-Path -LiteralPath $python)) {
        throw "python\python.exe was not found after extraction."
    }
    $downloadOk = $true
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    Write-Host "Portable runtime is ready."
}
catch {
    Write-Warning "Portable runtime download failed: $($_.Exception.Message)"
    Remove-Item -LiteralPath (Join-Path $root "python") -Recurse -Force -ErrorAction SilentlyContinue
}

if ($downloadOk) { exit 0 }

Write-Host ""
Write-Host "Falling back to a local Python environment..."
$sysPython = Get-Command python.exe -ErrorAction SilentlyContinue
if (-not $sysPython) {
    Write-Host ""
    Write-Host "[ERROR] Python was not found on this computer."
    Write-Host "Install Python 3.10+ from https://www.python.org/downloads/ (enable 'Add python.exe to PATH'),"
    Write-Host "or download C4EAI-Portable.zip from the GitHub Releases page and extract it here."
    exit 1
}

try {
    $version = & $sysPython.Source -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
    $parts = $version.Trim().Split(".")
    if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10)) {
        throw "Python 3.10+ is required, found $version."
    }

    $venv = Join-Path $root ".venv"
    $venvPython = Join-Path $venv "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPython)) {
        Write-Host "Creating .venv..."
        & $sysPython.Source -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw "python -m venv failed." }
    }

    Write-Host "Installing dependencies (this may take several minutes)..."
    & $venvPython -m pip install --upgrade pip --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
    & $venvPython -m pip install -r (Join-Path $root "backend\requirements.txt") -i https://pypi.tuna.tsinghua.edu.cn/simple --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw "dependency installation failed." }

    Write-Host "Local environment is ready."
    exit 0
}
catch {
    Write-Host ""
    Write-Host "[ERROR] $($_.Exception.Message)"
    Write-Host "You can also download C4EAI-Portable.zip from the GitHub Releases page and extract it here."
    exit 1
}
