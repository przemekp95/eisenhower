#!/usr/bin/env bash
set -euo pipefail

start_stores() {
  docker run --detach --name ci-backend-ai-mongodb --publish 27017:27017 mongo:7@sha256:be3d6353f3ea3fd3d22e016d19da20fcd6937eda0739eb6d2aeed335baa60f90
  docker run --detach --name ci-backend-ai-qdrant --publish 6333:6333 qdrant/qdrant:v1.12.0@sha256:dd037bc4175c162e23b87c8f584bff72fba65a49e2ff4540ae7e9ac76ed3fd73
  for _ in $(seq 1 30); do
    mongo_ready=false
    qdrant_ready=false
    docker exec ci-backend-ai-mongodb mongosh --quiet --eval 'db.adminCommand({ ping: 1 }).ok' | grep -qx 1 && mongo_ready=true
    curl --fail --silent http://127.0.0.1:6333/readyz >/dev/null && qdrant_ready=true
    if [[ "$mongo_ready" == true && "$qdrant_ready" == true ]]; then
      exit 0
    fi
    sleep 1
  done
  docker logs ci-backend-ai-mongodb
  docker logs ci-backend-ai-qdrant
  exit 1
}

install_ocr() {
  if [ -f /etc/apt/apt-mirrors.txt ]; then
    sudo sed -i '/azure\.archive\.ubuntu\.com/d' /etc/apt/apt-mirrors.txt
    grep -q 'archive\.ubuntu\.com' /etc/apt/apt-mirrors.txt
  fi
  sudo apt-get update
  sudo apt-get install --yes --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    build-essential libjpeg-dev zlib1g-dev libtiff-dev libfreetype6-dev liblcms2-dev libwebp-dev libopenjp2-7-dev libavif-dev
}

prepare_python() {
  python -m venv backend-ai/venv
  backend-ai/venv/bin/python -m pip install --upgrade pip
  if [[ "$FULL_CI" == true ]]; then
    node scripts/prepare-worktree-dependencies.mjs --only python
  else
    (cd backend-ai && venv/bin/python -m pip install -r requirements-dev.txt)
  fi
}

prepare_linter() {
  go install github.com/rhysd/actionlint/cmd/actionlint@v1.7.11
  echo "$(go env GOPATH)/bin" >> "$GITHUB_PATH"
}

# Separate output directories. Wait for every child even after a failure.
pids=()
start_stores & pids+=("$!")
(install_ocr && prepare_python) & pids+=("$!")
if [[ "$FULL_CI" == true ]]; then
  node scripts/prepare-worktree-dependencies.mjs --only node & pids+=("$!")
  prepare_linter & pids+=("$!")
fi
status=0
for pid in "${pids[@]}"; do
  wait "$pid" || status=$?
done
if (( status != 0 )); then exit "$status"; fi
echo "$PWD/backend-ai/venv/bin" >> "$GITHUB_PATH"
