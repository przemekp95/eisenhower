import json
from pathlib import Path


def test_mobile_login_requires_pkce_and_grants_only_app_permissions():
  path = Path(__file__).parents[1] / "local/identity/eisenhower-realm.json"
  realm = json.loads(path.read_text(encoding="utf-8"))
  matches = [c for c in realm["clients"] if c["clientId"] == "eisenhower-mobile"]
  assert len(matches) == 1
  client = matches[0]
  assert client["publicClient"] and client["enabled"] and client["standardFlowEnabled"]
  assert not client["directAccessGrantsEnabled"] and not client["implicitFlowEnabled"]
  assert not client["serviceAccountsEnabled"] and "secret" not in client
  assert client["attributes"]["pkce.code.challenge.method"] == "S256"
  assert client["redirectUris"] == ["eisenhowermatrix://oauth/callback"]
  assert client["webOrigins"] == []
  assert set(client["defaultClientScopes"]) == {
    "eisenhower-claims", "api-target", "tasks:read", "tasks:write",
    "calendar:read", "calendar:write", "knowledge:read", "ai:analyze",
  }
  assert client["optionalClientScopes"] == []
