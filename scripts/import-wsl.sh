#!/usr/bin/env bash
# Import a verified source archive on Debian/Ubuntu, including releases without bundled HTML.
set -euo pipefail
project=$(cd "$(dirname "$0")/.." && pwd)
cd "$project"
data=$(realpath -m "${PGDOC_DATA:-../pgdoc-data}")
mkdir -p "$data"
packages=(build-essential bzip2 flex bison perl pkg-config libxml2-utils xsltproc docbook-xml docbook-xsl python3-lxml)
missing=()
for package in "${packages[@]}"; do
    state=$(dpkg-query -W -f='${Status}' "$package" 2>/dev/null || true)
    if [[ $state != 'install ok installed' ]]; then missing+=("$package"); fi
done
if (( ${#missing[@]} )); then
    sudo apt-get update
    sudo apt-get install -y "${missing[@]}"
fi
if [[ -x "$data/bin/pgimport-linux" ]]; then
    importer=("$data/bin/pgimport-linux")
else
    importer=(go run -buildvcs=false ./cmd/pgimport)
fi
for release in "$@"; do
    "${importer[@]}" -data "$data" -python /usr/bin/python3 -release "$release"
done
