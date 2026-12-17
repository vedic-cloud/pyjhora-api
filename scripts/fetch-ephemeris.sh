#!/bin/sh
# Download the Swiss Ephemeris data files (years 1800-2399) and verify their checksums.
# Usage: scripts/fetch-ephemeris.sh [target_dir]   (default: ./ephe)
#
# The files come from the official Swiss Ephemeris repository by Astrodienst,
# licensed AGPL-3.0 or the Swiss Ephemeris Professional License.
set -eu

DEST="${1:-ephe}"
COMMIT="bab4682a1822be3c107b0d671aeabd0f1d832dc6"
BASE="https://raw.githubusercontent.com/aloistr/swisseph/${COMMIT}/ephe"

mkdir -p "$DEST"

fetch() {
  file="$1"
  sha="$2"
  if [ -f "$DEST/$file" ] && echo "$sha  $DEST/$file" | sha256sum -c - >/dev/null 2>&1; then
    echo "ok       $file (already present)"
    return
  fi
  curl -fsSL --retry 3 -o "$DEST/$file.tmp" "$BASE/$file"
  echo "$sha  $DEST/$file.tmp" | sha256sum -c - >/dev/null
  mv "$DEST/$file.tmp" "$DEST/$file"
  echo "fetched  $file"
}

# sha256sum is called shasum -a 256 on macOS.
if ! command -v sha256sum >/dev/null 2>&1; then
  sha256sum() { shasum -a 256 "$@"; }
fi

fetch sepl_18.se1 9f057b316b1890a7f9340d0bf92db96edbab4939dbcc54762b62f6a70a059eb0  # planets
fetch semo_18.se1 1ca07bd67c24374d77226180c20a4f9996cba013697894810518e7eb582ca4f7  # moon
fetch seas_18.se1 911a60ed2d706049dab426c03ebc58978fbef20ffd22f9ad957daa2a721e7d89  # main asteroids
