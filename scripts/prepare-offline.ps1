param(
    [string]$Python = 'python',
    [string[]]$Releases = @('16.8', '17.4', '17.5')
)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$data = [IO.Path]::GetFullPath((Join-Path $project '..\pgdoc-data'))
Push-Location $project
try {
    & (Join-Path $PSScriptRoot 'download-sources.ps1') -Releases $Releases
    $pins = Get-Content -Raw cmd/pgimport/releases.json | ConvertFrom-Json
    $manifests = @(Get-ChildItem -Path (Join-Path $data 'snapshots\*\manifest.json') -File -ErrorAction SilentlyContinue)
    $missing = foreach ($release in $Releases) {
        $found = $false
        foreach ($file in $manifests) {
            $manifest = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($manifest.release -eq $release -and $manifest.archive_sha256 -eq $pins.$release) {
                & $Python -m pgmanual --data $data verify $file.Directory.Name | Out-Host
                if ($LASTEXITCODE) { throw "Snapshot verification failed for $release" }
                $found = $true
                break
            }
        }
        if (-not $found) { $release }
    }
    if ($missing) {
        & (Join-Path $PSScriptRoot 'import-wsl.ps1') -Releases @($missing)
    }
    foreach ($model in @('embedding', 'generator')) {
        & $Python -m pgmanual --data $data download-models $model
        if ($LASTEXITCODE) { throw "Could not prepare the $model model" }
    }
} finally {
    Pop-Location
}
