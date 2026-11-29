#!/usr/bin/env bash
# Install the DjVu command line tools inside the project, without root.
#
# The script downloads the djvulibre-bin Debian/Ubuntu package and extracts it
# to .local/djvulibre.  The compression engine looks in that directory
# automatically.  The system libdjvulibre runtime (package libdjvulibre21) must
# already be installed; it usually is, or can be installed with apt.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$ROOT/.local/djvulibre"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if ! command -v apt-get >/dev/null 2>&1; then
    echo "apt-get est requis pour ce script." >&2
    exit 1
fi
if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "dpkg-deb est requis pour ce script." >&2
    exit 1
fi

cd "$TMP"
apt-get download djvulibre-bin
rm -rf "$DEST"
mkdir -p "$DEST"
dpkg-deb -x ./*.deb "$DEST"

echo "Outils DjVu installés dans $DEST/usr/bin"
"$DEST/usr/bin/cjb2" -help 2>&1 | head -n 1 || true
