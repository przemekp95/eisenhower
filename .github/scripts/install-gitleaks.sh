#!/usr/bin/env bash
# Gitleaks 8.30.1 ships a vulnerable Go runtime and archive libraries.
set -euo pipefail
mkdir -p "${1:?expected destination directory}"
dest=$(realpath "$1")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
export GOTOOLCHAIN=go1.27.5 CGO_ENABLED=0 GOWORK=off
commit=83d9cd684c87d95d656c1458ef04895a7f1cbd8e
curl -fsSL --retry 3 "https://codeload.github.com/gitleaks/gitleaks/tar.gz/$commit" -o source.tar.gz
echo '6b2638a733b85619dc80bdf28e84e4fed7e526a761ab5c148fbf67695aea2115  source.tar.gz' | sha256sum -c -
tar -xzf source.tar.gz --strip-components=1
go mod edit -go=1.25.0 -require=github.com/andybalholm/brotli@v1.2.7 \
  -require=github.com/klauspost/compress@v1.20.2 -require=github.com/ulikunitz/xz@v0.5.15 \
  -require=golang.org/x/text@v0.39.0 -require=golang.org/x/sync@v0.21.0
cat >>go.sum <<'SUMS'
github.com/andybalholm/brotli v1.2.7 h1:UgafRPGMam5ySHfRkhthMqOFA6IFoeF3D7mWIDLjG5A=
github.com/andybalholm/brotli v1.2.7/go.mod h1:rzTDkvFWvIrjDXZHkuS16NPggd91W3kUSvPlQ1pLaKY=
github.com/klauspost/compress v1.20.2 h1:v5tiZvm1KGLyg5d5oXdXe3lsSPrbEUiKoXGia//I7Qo=
github.com/klauspost/compress v1.20.2/go.mod h1:LUdAzn7YLVvxLpc7y3V1m40wESHTgc1422pwwBSKYuI=
github.com/ulikunitz/xz v0.5.15 h1:9DNdB5s+SgV3bQ2ApL10xRc35ck0DuIX/isZvIk+ubY=
github.com/ulikunitz/xz v0.5.15/go.mod h1:nbz6k7qbPmH4IRqmfOplQw/tblSgqTqBwxkY0oWt/14=
golang.org/x/sync v0.21.0 h1:HLII4xRRTtCRkxYp4HNFF0Js/Og6q2i++KXbg0gHCwM=
golang.org/x/sync v0.21.0/go.mod h1:9xrNwdLfx4jkKbNva9FpL6vEN7evnE43NNNJQ2LF3+0=
golang.org/x/text v0.39.0 h1:UbZz4pLOvn600D6Oh6GGEI6VAmndrEBLv8/6BEXzyus=
golang.org/x/text v0.39.0/go.mod h1:3UwRclnC2g0TU9x8PZiyfOajCd1zaUNHF9cvqcQZ+ZM=
SUMS
go build -mod=readonly -trimpath -ldflags '-s -w -X github.com/zricethezav/gitleaks/v8/version.Version=8.30.1' -o "$dest/gitleaks" .
