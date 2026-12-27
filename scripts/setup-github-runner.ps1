param(
    [Parameter(Mandatory = $false)]
    [string]$RepoUrl,

    [Parameter(Mandatory = $false)]
    [string]$Token,

    [Parameter(Mandatory = $false)]
    [string]$RunnerName = "$env:COMPUTERNAME-spotify",

    [Parameter(Mandatory = $false)]
    [string]$Labels = "spotify",

    [Parameter(Mandatory = $false)]
    [switch]$NoService
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Resolve-RunnerDirectory {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Root
    )

    $candidates = @(
        (Join-Path $Root "actions-runner"),
        (Join-Path $Root "actions-runner\\actions-runner")
    )

    foreach ($candidate in $candidates) {
        $configPath = Join-Path $candidate "config.cmd"
        if (Test-Path $configPath) {
            return $candidate
        }
    }

    throw "Impossible de trouver config.cmd. Verifie le dossier actions-runner."
}

function Normalize-RepoUrl {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Url
    )

    $normalized = $Url.Trim()

    if ($normalized -match "^git@github\.com:(.+)\.git$") {
        $normalized = "https://github.com/$($Matches[1])"
    }

    if ($normalized -match "^https://github\.com/.+\.git$") {
        $normalized = $normalized -replace "\.git$", ""
    }

    if ($normalized -notmatch "^https://github\.com/[^/]+/[^/]+$") {
        throw "URL GitHub invalide: '$Url'. Format attendu: https://github.com/owner/repo"
    }

    return $normalized
}

if (-not $RepoUrl) {
    $remote = (git -C $PSScriptRoot config --get remote.origin.url) 2>$null
    if (-not $remote) {
        throw "Impossible de lire remote.origin.url. Passe -RepoUrl explicitement."
    }
    $RepoUrl = $remote
}
$RepoUrl = Normalize-RepoUrl -Url $RepoUrl

if (-not $Token) {
    $secureToken = Read-Host "Colle le token d'enregistrement GitHub (Runner token)" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
    try {
        $Token = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

if (-not $Token) {
    throw "Token runner manquant."
}

$runnerDir = Resolve-RunnerDirectory -Root $PSScriptRoot
Write-Host "Runner directory: $runnerDir"
Write-Host "Repository URL:   $RepoUrl"
Write-Host "Runner name:      $RunnerName"
Write-Host "Labels:           $Labels"

Push-Location $runnerDir
try {
    $configArgs = @(
        "--unattended",
        "--url", $RepoUrl,
        "--token", $Token,
        "--name", $RunnerName,
        "--work", "_work",
        "--replace"
    )

    if ($Labels) {
        $configArgs += @("--labels", $Labels)
    }

    if (-not $NoService) {
        $configArgs += "--runasservice"
    }

    & .\config.cmd @configArgs
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        $isConfiguredNow = (Test-Path ".runner") -and (Test-Path ".credentials")
        if ($isConfiguredNow -and -not $NoService) {
            Write-Warning "Runner configure, mais service Windows non installe (droits admin requis)."
            Write-Host "Tu peux lancer le runner en mode manuel avec .\\run.cmd"
            Write-Host "Ou relancer ce script dans un PowerShell 'Executer en tant qu'administrateur'."
            return
        }
        throw "La configuration du runner a echoue (code $exitCode)."
    }

    Write-Host ""
    Write-Host "Configuration terminee."

    if ($NoService) {
        Write-Host "Demarrage manuel:"
        Write-Host "  cd `"$runnerDir`""
        Write-Host "  .\\run.cmd"
    }
    else {
        $services = Get-Service | Where-Object { $_.Name -like "actions.runner*" }
        if ($services) {
            Write-Host "Service(s) detecte(s):"
            $services | ForEach-Object {
                Write-Host "  $($_.Name) - $($_.Status)"
            }
        }
        else {
            Write-Host "Aucun service detecte automatiquement. Verifie dans services.msc."
        }
    }
}
finally {
    Pop-Location
}
