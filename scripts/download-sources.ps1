param(
    [string]$Directory = (Join-Path (Split-Path $PSScriptRoot -Parent) '..\pgdoc-data\archives'),
    [string[]]$Releases = @('16.8', '17.4')
)
$ErrorActionPreference = 'Stop'
$pins = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot '..\cmd\pgimport\releases.json') | ConvertFrom-Json
$folder = New-Item -ItemType Directory -Path $Directory -Force
foreach ($release in $Releases) {
    $digest = $pins.psobject.Properties[$release]
    if (-not $digest) { throw "Unsupported release $release" }
    $name = "postgresql-$release.tar.bz2"
    $archive = Join-Path $folder.FullName $name
    if (Test-Path -LiteralPath $archive) {
        if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $digest.Value) {
            throw "Checksum mismatch in existing $archive"
        }
    } else {
        $transfer = "$archive.$([guid]::NewGuid()).part"
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "https://ftp.postgresql.org/pub/source/v$release/$name" -OutFile $transfer
            if ((Get-FileHash -LiteralPath $transfer -Algorithm SHA256).Hash -ne $digest.Value) {
                throw "Checksum mismatch for $name"
            }
            [IO.File]::Move($transfer, $archive)
        } finally {
            if (Test-Path -LiteralPath $transfer) { Remove-Item -LiteralPath $transfer }
        }
    }
    Write-Output "Verified $archive"
}
