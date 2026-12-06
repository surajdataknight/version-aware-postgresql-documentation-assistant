param([string[]]$Releases = @('17.4'))
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$data = [IO.Path]::GetFullPath((Join-Path $project '..\pgdoc-data'))
$bin = New-Item -Force -ItemType Directory (Join-Path $data 'bin')
Push-Location $project
$previousOS = $env:GOOS
$previousArch = $env:GOARCH
try {
    $env:GOOS='linux'
    $env:GOARCH='amd64'
    go build -buildvcs=false -o (Join-Path $bin.FullName 'pgimport-linux') ./cmd/pgimport
    if ($LASTEXITCODE) { throw 'Linux importer build failed' }
    wsl.exe --cd $project -- bash scripts/import-wsl.sh @Releases
    if ($LASTEXITCODE) { throw 'WSL import failed' }
} finally {
    $env:GOOS=$previousOS
    $env:GOARCH=$previousArch
    Pop-Location
}
