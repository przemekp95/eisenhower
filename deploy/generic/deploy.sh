#!/usr/bin/env bash
set -euo pipefail

test "$#" -eq 2 || test "$#" -eq 3 || {
  echo "Usage: deploy.sh RELEASE_MANIFEST ENV_FILE [PRIVATE_RAG_ACTIVATION_RECEIPT]" >&2
  exit 2
}
manifest_path=${1:?release manifest path is required}
source_env=${2:?deployment environment file is required}
activation_receipt=${3:-}
deploy_root=${EISENHOWER_DEPLOY_ROOT:-$(pwd)}
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
state_dir="$deploy_root/.deploy"
marker="$deploy_root/.eisenhower-deployment"

test -f "$marker" || { echo "Deployment ownership marker is missing." >&2; exit 1; }
test -s "$manifest_path"
test -s "$source_env"
# Compose gives inherited variables precedence over --env-file. Only use release values.
unset AMD_GUFO_IMAGE AMD_RESPONSE_IMAGE RAG_RETRIEVAL_STRATEGY RAG_GENERATION_ENABLED RAG_RESPONSE_ENABLED
gufo=false
if [ -n "$activation_receipt" ]; then
  "$script_dir/verify-private-rag.sh" "$activation_receipt" "$manifest_path" "$source_env"
  if jq -e '.models.generator.name == "Qwen4-35B-A3B-Gufo"' "$activation_receipt" >/dev/null; then
    gufo=true
  fi
fi
if ! "$gufo" && grep -q 'hybrid-gufo-v36' "$source_env"; then
  echo "Gufo requires a matching activation receipt" >&2
  exit 1
fi
mkdir -p "$state_dir"
chmod 0700 "$state_dir"

generated_env=$(mktemp "$state_dir/release-env.XXXXXX")
trap 'rm -f "$generated_env"' EXIT
chmod 0600 "$generated_env"

require_digest() {
  local manifest=$1 output=$2 name=$3 variable=$4 digest
  digest=$(jq -er --arg name "$name" '.images[] | select(.name == $name) | .digest | select(test("@sha256:[0-9a-f]{64}$"))' "$manifest")
  printf '%s=%s\n' "$variable" "$digest" >> "$output"
}

build_release_env() {
  local manifest=$1 output=$2 sha
  sha=$(jq -er '.release_sha | select(test("^[0-9a-f]{40}$"))' "$manifest")
  cp "$source_env" "$output"
  printf '\nAPP_ENV=production\nAUTH_MODE=oidc\nRELEASE_SHA=%s\n' "$sha" >> "$output"
  require_digest "$manifest" "$output" backend-ai-boundary AI_BOUNDARY_IMAGE
  require_digest "$manifest" "$output" backend-ai-classifier AI_CLASSIFIER_IMAGE
  require_digest "$manifest" "$output" backend-ai-knowledge AI_KNOWLEDGE_IMAGE
  require_digest "$manifest" "$output" backend-ai-ingest AI_INGEST_IMAGE
  require_digest "$manifest" "$output" backend-ai-response-rocm AMD_RESPONSE_IMAGE
  require_digest "$manifest" "$output" backend-node API_IMAGE
  require_digest "$manifest" "$output" mcp MCP_IMAGE
  require_digest "$manifest" "$output" web WEB_IMAGE
}

release_sha=$(jq -er '.release_sha | select(test("^[0-9a-f]{40}$"))' "$manifest_path")
build_release_env "$manifest_path" "$generated_env"

compose=(docker compose --project-directory "$deploy_root" --env-file "$generated_env" -f "$deploy_root/compose.yaml")
if [ -n "$activation_receipt" ]; then
  compose+=(-f "$deploy_root/deploy/inference/compose.amd.yaml" --profile inference-amd)
  if ! "$gufo"; then
    compose+=(-f "$deploy_root/deploy/inference/compose.metrics.yaml")
  fi
fi
if "$gufo"; then
  require_digest "$manifest_path" "$generated_env" backend-ai-gufo-rocm AMD_GUFO_IMAGE
  compose+=(-f "$deploy_root/deploy/inference/compose.gufo.yaml")
  "${compose[@]}" config --format json | jq -e --slurpfile receipt "$activation_receipt" '
    .services as $s | $receipt[0] as $r |
    $s.inference.image == $r.models.generator.image_digest
    and $s.reranker.image == $r.models.reranker.image_digest
    and $s["knowledge-service"].environment.RAG_RESPONSE_ALLOWED_USERS == $r.response_users[0]
    and $s["knowledge-service"].environment.RAG_ALLOWED_TENANTS == $r.tenant_id
    and $s["knowledge-service"].environment.LLAMAINDEX_CANDIDATE_COLLECTION == $r.collection
    and $s["knowledge-service"].environment.RAG_GENERATION_ENABLED == "true"
    and $s["knowledge-service"].environment.RAG_RESPONSE_ENABLED == "true"
  ' >/dev/null
fi
"${compose[@]}" config --quiet
"${compose[@]}" pull

previous_manifest="$state_dir/active-release-manifest.json"
rollback_manifest="$state_dir/rollback-release-manifest.json"
if [ -s "$previous_manifest" ]; then cp "$previous_manifest" "$rollback_manifest"; fi

rollback() {
  if [ -s "$rollback_manifest" ]; then
    echo "Deployment failed; restoring the previous immutable manifest." >&2
    rollback_env=$(mktemp "$state_dir/rollback-env.XXXXXX")
    chmod 0600 "$rollback_env"
    build_release_env "$rollback_manifest" "$rollback_env"
    if "$gufo"; then
      printf '\nRAG_RESPONSE_ENABLED=false\nRAG_GENERATION_ENABLED=false\nRAG_RETRIEVAL_STRATEGY=dense-v1\n' >> "$rollback_env"
    fi
    set +e
    docker compose --project-directory "$deploy_root" --env-file "$rollback_env" \
      -f "$deploy_root/compose.yaml" pull
    docker compose --project-directory "$deploy_root" --env-file "$rollback_env" \
      -f "$deploy_root/compose.yaml" up -d --remove-orphans --wait
    rollback_status=$?
    rm -f "$rollback_env"
    set -e
    return "$rollback_status"
  fi
}
trap rollback ERR
trap 'rm -f "$generated_env"' EXIT
"${compose[@]}" up -d --remove-orphans --wait

for service in web api-service ai-service classifier-service knowledge-service rag-worker mcp-service; do
  container_id=$("${compose[@]}" ps -q "$service")
  test -n "$container_id"
  test "$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$container_id")" = "$release_sha"
done
if [ -n "$activation_receipt" ]; then
  for service in inference reranker; do
    container_id=$("${compose[@]}" ps -q "$service")
    test -n "$container_id"
    if "$gufo"; then
      role=generator
      if [ "$service" = reranker ]; then role=reranker; fi
      expected=$(jq -er --arg role "$role" '.models[$role].image_digest' "$activation_receipt")
      test "$(docker inspect --format '{{.Config.Image}}' "$container_id")" = "$expected"
    fi
    test "$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$container_id")" = "$release_sha"
  done
fi

cp "$manifest_path" "$state_dir/active-release-manifest.json"
chmod 0600 "$state_dir/active-release-manifest.json"
rm -f "$rollback_manifest"
trap - ERR EXIT
rm -f "$generated_env"
