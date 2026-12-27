#!/bin/sh
# Existing Keycloak realms skip startup import. Add only the missing native client.
set -eu
realm_file=$(dirname "$0")/eisenhower-realm.json
client=$(jq -ce '[.clients[] | select(.clientId == "eisenhower-mobile")] |
  if length == 1 then .[0] else error("Expected one mobile client") end' "$realm_file")

printf '%s\n' "$client" | docker exec -i "${IDENTITY_CONTAINER:-eisenhower-identity-service-1}" sh -eu -c '
  umask 077
  dir=$(mktemp -d)
  trap "rm -f $dir/client.json $dir/config; rmdir $dir" EXIT
  cat > "$dir/client.json"
  admin() {
    /opt/keycloak/bin/kcadm.sh "$@" --config "$dir/config"
  }
  admin config credentials --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" \
    --server http://127.0.0.1:8080/identity --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME"
  existing=$(admin get clients -r eisenhower -q clientId=eisenhower-mobile --fields id --format csv --noquotes)
  if [ -n "$existing" ]; then
    echo "Mobile client already exists. No changes made."
    exit 0
  fi
  admin create clients -r eisenhower -f "$dir/client.json" >/dev/null
'
