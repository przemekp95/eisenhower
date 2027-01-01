#!/usr/bin/env bash
# Run on the clean checkout, before CI installs dependencies or generates files.
set -euo pipefail
bin="${RUNNER_TEMP:?}/scanners"
reports="$RUNNER_TEMP/filesystem-sarif"
sbom="$RUNNER_TEMP/filesystem.syft.json"
mkdir "$reports"
# Do not discover scanner overrides or suppressions in the checkout or home.
config="$RUNNER_TEMP/scanner-defaults.yaml"
echo '{}' >"$config"
export GRYPE_DB_CACHE_DIR="$RUNNER_TEMP/grype-db"
export GRYPE_DB_MAX_ALLOWED_BUILT_AGE=48h GRYPE_DB_VALIDATE_AGE=true
export GRYPE_CHECK_FOR_APP_UPDATE=false SYFT_CHECK_FOR_APP_UPDATE=false
export SYFT_JAVASCRIPT_INCLUDE_DEV_DEPENDENCIES=true

# Keep the other scanner's evidence even on install errors or findings.
status=0
.github/scripts/install-gitleaks.sh "$bin" &&
  "$bin/gitleaks" dir --config .gitleaks.toml --ignore-gitleaks-allow \
    --gitleaks-ignore-path "$RUNNER_TEMP" --redact=100 \
    --report-format sarif --report-path "$reports/gitleaks.sarif" . || status=1
.github/scripts/install-anchore.sh "$bin" &&
  "$bin/syft" --config "$config" dir:. -o "syft-json=$sbom" &&
  jq -e '.artifacts | length > 0' "$sbom" >/dev/null &&
  "$bin/grype" --config "$config" "sbom:$sbom" --fail-on high -o "sarif=$RUNNER_TEMP/grype.sarif" || status=1
# Syft roots files at / inside a directory SBOM. GitHub needs checkout-relative URIs.
jq '(.runs[].results[]?.locations[]?.physicalLocation.artifactLocation.uri) |= ltrimstr("/")' \
  "$RUNNER_TEMP/grype.sarif" >"$reports/grype.sarif"
for tool in grype gitleaks; do
  test -s "$reports/$tool.sarif"
  jq -e '.version == "2.1.0" and (.runs | length > 0)' "$reports/$tool.sarif" >/dev/null
done
exit "$status"
