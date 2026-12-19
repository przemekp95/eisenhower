from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = ROOT / "compose.yaml"
MCP_DOCKERFILE_PATH = ROOT / "mcp" / "eisenhower_adapter" / "Dockerfile"
PROVIDER_STACKS = (
  ROOT / "deploy" / "inference" / "compose.amd.yaml",
  ROOT / "deploy" / "inference" / "compose.nvidia.yaml",
)
PRIVATE_SERVICES = {
  "mongodb", "qdrant", "api-service", "ai-service", "n8n",
  "prometheus", "grafana", "oauth2-proxy",
}
MANDATORY_ADMIN_SERVICES = {"n8n", "prometheus", "grafana", "oauth2-proxy"}
INFERENCE_CONTRACT = {
  "INFERENCE_BASE_URL",
  "INFERENCE_API_KEY",
  "INFERENCE_ALLOWED_HOSTS",
}


def _compose() -> dict:
  assert COMPOSE_PATH.is_file(), "compose.yaml must be the canonical application topology"
  return yaml.safe_load(COMPOSE_PATH.read_text())


def _environment_names(service: dict) -> set[str]:
  environment = service.get("environment", {})
  if isinstance(environment, dict):
    return set(environment)
  return {str(item).split("=", 1)[0] for item in environment}


def _safe_render_environment(app_env: str) -> dict[str, str]:
  text = COMPOSE_PATH.read_text()
  required = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*):\?", text))
  values = {name: "contract-placeholder" for name in required}
  for name in required:
    if name.endswith("_CPU_LIMIT"):
      values[name] = "1.0"
    elif name.endswith("_MEMORY_LIMIT"):
      values[name] = "1g"
    elif name.endswith(("_PID_LIMIT", "_THREADS", "_MAX_QUEUED")):
      values[name] = "1"
    elif name.endswith("_ROOT"):
      values[name] = "/tmp/eisenhower-contract"
    elif name.endswith("_FILE"):
      values[name] = "/tmp/eisenhower-contract.json"
  values.update({
    "APP_ENV": app_env,
    "AUTH_MODE": "oidc",
    "RELEASE_SHA": "1" * 40,
    "OIDC_ISSUER": "https://identity.example.test/realms/eisenhower",
    "OIDC_AUDIENCE": "eisenhower-api",
    "OIDC_JWKS_URL": "https://identity.example.test/jwks",
    "CORS_ALLOW_ORIGINS": "https://app.example.test",
    "INFERENCE_BASE_URL": "https://inference.example.test/v1",
    "INFERENCE_API_KEY": "i" * 32,
    "INFERENCE_ALLOWED_HOSTS": "inference.example.test",
    "GATEWAY_PORT": "8443",
  })
  return {**os.environ, **values}


def _render(app_env: str) -> dict:
  result = subprocess.run(
    ["docker", "compose", "--profile", "*", "-f", str(COMPOSE_PATH), "config", "--format", "json"],
    cwd=ROOT,
    env=_safe_render_environment(app_env),
    check=True,
    capture_output=True,
    text=True,
  )
  return json.loads(result.stdout)


def _graph(rendered: dict) -> dict:
  return {
    name: {
      "depends_on": sorted(service.get("depends_on", {})),
      "networks": sorted(service.get("networks", {})),
      "profiles": sorted(service.get("profiles", [])),
    }
    for name, service in rendered["services"].items()
  }


def test_canonical_compose_has_one_ingress_and_private_internal_services():
  services = _compose()["services"]
  published = {name for name, service in services.items() if service.get("ports")}

  assert published == {"gateway"}
  assert PRIVATE_SERVICES <= set(services)
  for name in PRIVATE_SERVICES:
    assert not services[name].get("ports"), f"{name} must remain private"


def test_admin_services_are_mandatory_healthy_and_use_the_same_private_graph():
  services = _compose()["services"]

  assert MANDATORY_ADMIN_SERVICES <= set(services)
  for name in MANDATORY_ADMIN_SERVICES:
    assert not services[name].get("profiles"), f"{name} must be unconditional"
    assert not services[name].get("ports"), f"{name} must remain private"
    assert services[name].get("healthcheck"), f"{name} must be health-gated"

  gateway_dependencies = set(services["gateway"].get("depends_on", {}))
  assert MANDATORY_ADMIN_SERVICES <= gateway_dependencies


def test_application_uses_one_three_variable_inference_contract_and_external_provider_stacks():
  services = _compose()["services"]
  inference_consumers = [
    name for name, service in services.items()
    if INFERENCE_CONTRACT <= _environment_names(service)
  ]

  assert inference_consumers
  assert "inference" not in services
  for provider_path in PROVIDER_STACKS:
    provider_services = yaml.safe_load(provider_path.read_text())["services"]
    assert "inference" in provider_services
    assert not ({"web", "api-service", "ai-service", "mongodb", "qdrant", "n8n"} & set(provider_services))


def test_ai_boundary_routes_capabilities_to_the_dedicated_knowledge_runtime():
  environment = _compose()["services"]["ai-service"]["environment"]

  assert (
    "KNOWLEDGE_SERVICE_URL=${KNOWLEDGE_SERVICE_URL:-http://knowledge-service:8000}"
    in environment
  )


def test_amd_provider_roles_use_the_same_release_bound_image():
  services = yaml.safe_load(PROVIDER_STACKS[0].read_text())["services"]

  assert services["inference"]["image"] == services["reranker"]["image"]
  assert services["inference"]["image"].startswith("${AMD_RESPONSE_IMAGE:?")
  assert not services["inference"].get("ports")
  assert not services["reranker"].get("ports")


def test_dev_and_prod_render_the_identical_service_graph():
  assert _graph(_render("development")) == _graph(_render("production"))


def test_first_party_writers_wait_for_initialized_runtime_volumes():
  services = _compose()["services"]
  runtime_writers = {
    "ai-service",
    "api-service",
    "classifier-service",
    "knowledge-service",
    "rag-worker",
    "mcp-service",
  }

  for name in runtime_writers:
    dependency = services[name].get("depends_on", {}).get("audit-volume-init")
    assert dependency == {"condition": "service_completed_successfully"}, name


def test_runtime_volume_initializer_owns_writable_mounts_and_exposes_promotion_read_only():
  initializer = _compose()["services"]["audit-volume-init"]
  destinations = {
    mount["target"] if isinstance(mount, dict) else mount.split(":", 1)[1]
    for mount in initializer["volumes"]
  }
  command = " ".join(initializer["command"])

  assert destinations == {
    "/audit",
    "/rag-jobs",
    "/model-cache",
    "/promotion",
    "/classifier-runtime",
    "/knowledge-runtime",
    "/ingest-runtime",
  }
  for destination in destinations - {"/promotion"}:
    assert f"chown 65532:65532 {destination}" in command
  assert "chgrp 1001 /promotion" in command
  assert "chmod 2750 /promotion" in command
  assert "chgrp 1001 /promotion/current.json" in command
  assert "chmod 0640 /promotion/current.json" in command
  assert initializer["restart"] == "no"
  assert _compose()["services"]["rag-worker"]["group_add"] == ["1001"]


def test_mcp_runtime_discovers_installed_console_script():
  dockerfile = MCP_DOCKERFILE_PATH.read_text()

  assert re.search(r"(?m)^\s*PATH=/opt/python/bin:", dockerfile)


def test_mcp_secret_tmpfs_is_owned_by_the_image_runtime_user():
  mcp = _compose()["services"]["mcp-service"]

  assert mcp["tmpfs"] == ["/run/eisenhower:mode=0700,uid=65532,gid=65532"]


def test_gufo_overlay_replaces_generator_only_and_keeps_private_authentication():
  env = _safe_render_environment("production")
  for key in re.findall(r"\$\{([A-Z][A-Z0-9_]*):\?", PROVIDER_STACKS[0].read_text()):
    env.setdefault(key, "1g" if "MEMORY_LIMIT" in key else "1")
  env.update(AMD_GUFO_IMAGE="registry/gufo@sha256:" + "a"*64,
             AMD_RESPONSE_IMAGE="registry/rank@sha256:" + "b"*64)
  result = subprocess.run(
    ["docker", "compose", "--profile", "inference-amd", "-f", str(COMPOSE_PATH),
     "-f", str(PROVIDER_STACKS[0]), "-f", "deploy/inference/compose.gufo.yaml", "config", "--format", "json"],
    cwd=ROOT, env=env, check=True, capture_output=True, text=True)
  services = json.loads(result.stdout)["services"]
  gufo = services["inference"]
  assert gufo["image"] == env["AMD_GUFO_IMAGE"]
  assert not gufo.get("command") and not gufo.get("ports")
  assert gufo["volumes"][0]["target"] == "/mnt/models" and gufo["volumes"][0]["read_only"]
  assert "gufo-server" in gufo["networks"]["application"]["aliases"]
  assert gufo["environment"]["INFERENCE_API_KEY"] == env["INFERENCE_API_KEY"]
  assert gufo["healthcheck"]["test"] == ["CMD", "/usr/local/bin/gufo-private", "probe"]
  assert services["reranker"]["image"] == env["AMD_RESPONSE_IMAGE"]
  assert services["knowledge-service"]["environment"]["INFERENCE_BASE_URL"] == "http://gufo-server:18335/api/v1"
