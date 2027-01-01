#!/usr/bin/env bash
# Build the pinned releases with the GO-2026-7051 fix missing in their binaries.
set -euo pipefail
mkdir -p "${1:?expected destination directory}"
dest=$(realpath "$1")
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GOTOOLCHAIN=go1.27.5 CGO_ENABLED=0 GOWORK=off

build() (
  tool=$1 version=$2 commit=$3 digest=$4
  mkdir "$tmp/$tool"
  cd "$tmp/$tool"
  curl -fsSL --retry 3 "https://codeload.github.com/anchore/$tool/tar.gz/$commit" -o source.tar.gz
  echo "$digest  source.tar.gz" | sha256sum -c -
  tar -xzf source.tar.gz --strip-components=1
  go mod edit -require=golang.org/x/net@v0.64.0 -require=golang.org/x/crypto@v0.60.0
  cat >>go.sum <<'SUMS'
golang.org/x/crypto v0.60.0 h1:ZZMKc4TJTB73XU6H3cfAlI5bOWTnn47DUwAop52Vv/I=
golang.org/x/crypto v0.60.0/go.mod h1:NhOHI5RBk/SM9yMD4GtHS6kNo+dnvAWYDXffMinM6+U=
golang.org/x/net v0.64.0 h1:53ifrhEzp+ONK30skBCpjs0ucZyn/eIpWUhqQQjrFNM=
golang.org/x/net v0.64.0/go.mod h1:gOcQcV4PHo2QhD63hJ2d6hB5KrznRWNqYXmFsfIVSWc=
SUMS
  go build -mod=readonly -trimpath -tags containers_image_openpgp,exclude_graphdriver_btrfs \
    -ldflags "-s -w -X main.version=$version -X main.gitCommit=$commit" -o "$dest/$tool" "./cmd/$tool"
  go version -m "$dest/$tool" | grep -F $'dep\tgolang.org/x/net\tv0.64.0\t'
)
build grype 0.124.0 f28c64817b91de352e6ecc6e90303b644c627b70 4835ec61b414087c3a4cadbb6307a8fa1948689cf6afba24954e9bd5d443cffb
build syft 1.58.0 0849d9ac0695f61ecbfa508ae7371db90d35ddea 01588d7a29cf08c67d7fe408256a5ca0d9f058945ba593f4ed489fd4bd0e8d50
