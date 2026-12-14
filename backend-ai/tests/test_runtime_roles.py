from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]


def test_ai_images_install_role_specific_dependencies_without_model_prefetch():
  dockerfile = (ROOT / "backend-ai" / "Dockerfile").read_text(encoding="utf-8")
  requirements = {
    name: (ROOT / "backend-ai" / f"requirements-{name}.txt").read_text(encoding="utf-8")
    for name in ("boundary", "classifier", "knowledge", "ingest")
  }

  for target in ("boundary", "classifier", "knowledge", "ingest"):
    assert f"AS {target}" in dockerfile
    assert f"requirements-{target}.txt" in dockerfile
  assert "SentenceTransformer(" not in dockerfile
  assert "torch==" not in requirements["boundary"]
  assert "sentence-transformers" not in requirements["boundary"]
  assert "docling" not in requirements["classifier"]
  assert "unstructured" not in requirements["knowledge"]
  assert "docling" in requirements["ingest"]
  assert "en_core_web_sm-3.8.0-py3-none-any.whl" in requirements["ingest"]
  assert "sha256=1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85" in requirements["ingest"]
  ingest_stage = dockerfile.split("FROM runtime-base AS ingest", maxsplit=1)[1]
  assert "COPY --from=dependencies-ingest /opt/python /opt/python" in ingest_stage
  assert "mesa-gl=26.2.0-r0" in ingest_stage


def test_rocm_knowledge_image_is_dedicated_and_does_not_include_vllm_or_ingest_tools():
  dockerfile = (ROOT / "backend-ai" / "Dockerfile.rocm").read_text(encoding="utf-8")

  assert "rocm/pytorch@sha256:4449f856653602317e4101a76fce599c7fcd58ccec2e539951fce5f73083179e" in dockerfile
  assert "eisenhower.runtime.role=knowledge-rocm" in dockerfile
  assert "requirements-knowledge-rocm.txt" in dockerfile
  assert "apt-get upgrade -y" in dockerfile
  assert "vllm/vllm-openai-rocm" not in dockerfile
  assert "tesseract" not in dockerfile
  assert "poppler" not in dockerfile
  assert "pytesseract" not in dockerfile

  provider = (ROOT / "deploy" / "inference" / "compose.amd.yaml").read_text(encoding="utf-8")
  assert "AMD_INFERENCE_IMAGE" not in provider


def test_rocm_response_image_is_hardened_pinned_and_built_for_both_response_roles():
  dockerfile = (ROOT / "backend-ai" / "Dockerfile.response-rocm").read_text(encoding="utf-8")
  provider = (ROOT / "deploy" / "inference" / "compose.amd.yaml").read_text(encoding="utf-8")

  assert "cgr.dev/chainguard/python@sha256:14acabef9a759e7d07bf647afec92bc28cbe0f89c978fe426411c85035121c14" in dockerfile
  assert "torch==2.13.0+rocm7.2" in (ROOT / "backend-ai/requirements-response-rocm.txt").read_text()
  assert "requirements-response-rocm.txt" in dockerfile
  assert "libatomic" in dockerfile
  assert "USER 65532:65532" in dockerfile
  assert "app.response_runtime" in dockerfile
  assert "vllm/vllm-openai-rocm" not in dockerfile
  assert "flash-attn" not in dockerfile
  assert "python -m pip check" in dockerfile
  assert provider.count("AMD_RESPONSE_IMAGE") == 2
  assert "AMD_INFERENCE_IMAGE" not in provider
  assert "AMD_RERANKER_IMAGE" not in provider
  assert "ports:" not in provider


def test_canonical_compose_keeps_roles_private_and_admin_stack_mandatory():
  compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
  services = compose["services"]

  assert services["ai-service"]["image"].startswith("${AI_BOUNDARY_IMAGE")
  assert "profiles" not in services["ai-service"]
  assert "profiles" not in services["classifier-service"]
  for service in ("n8n", "prometheus", "grafana", "oauth2-proxy"):
    assert "profiles" not in services[service]
    assert "ports" not in services[service]
    assert services[service]["healthcheck"]
  assert {name for name, service in services.items() if service.get("ports")} == {"gateway"}
  assert services["ai-service"]["mem_limit"]
  assert services["ai-service"]["cpus"]
  assert services["ai-service"]["pids_limit"]
  for service in ("classifier-service", "knowledge-service", "rag-worker"):
    environment = services[service]["environment"]
    assert "HF_HUB_OFFLINE=1" in environment
    assert "TRANSFORMERS_OFFLINE=1" in environment
  worker = services["rag-worker"]
  assert services["knowledge-service"]["command"] == [
    "python", "-m", "uvicorn", "app.knowledge_runtime:from_environment", "--factory",
    "--host", "0.0.0.0", "--port", "8000", "--workers", "1",
  ]
  assert worker["command"] == ["python", "-m", "app.worker_runtime"]
  assert "DOCLING_ARTIFACTS_PATH=/app/docling-artifacts" in worker["environment"]
  assert (
    "DOCLING_ARTIFACTS_MANIFEST_SHA256="
    "${DOCLING_ARTIFACTS_MANIFEST_SHA256:?approved Docling artifact manifest digest is required}"
  ) in worker["environment"]
  assert (
    "${AI_DOCLING_ARTIFACT_ROOT:?approved Docling artifact directory is required}:"
    "/app/docling-artifacts:ro"
  ) in worker["volumes"]
  assert "NUMBA_CACHE_DIR=/app/runtime/numba" in worker["environment"]
  assert "MPLCONFIGDIR=/app/runtime/matplotlib" in worker["environment"]
  assert "XDG_CACHE_HOME=/app/runtime/cache" in worker["environment"]

  deploy_script = (ROOT / "deploy" / "generic" / "deploy.sh").read_text(encoding="utf-8")
  assert "release-manifest" in deploy_script
  assert "APP_ENV=production" in deploy_script
  assert "AUTH_MODE=oidc" in deploy_script


def test_amd_vllm_lifecycle_is_private_bounded_and_opt_in():
  compose = yaml.safe_load((ROOT / "deploy" / "inference" / "compose.amd.yaml").read_text())
  inference = compose["services"]["inference"]

  assert "--enable-sleep-mode" not in inference["command"]
  assert "VLLM_SERVER_DEV_MODE" not in str(inference)
  assert "ports" not in inference
  assert inference["expose"] == ["8000"]
  assert inference["pids_limit"]
  assert inference["mem_limit"]
  assert inference["cpus"]
  assert "HF_HUB_OFFLINE=1" in inference["environment"]
  assert "TRANSFORMERS_OFFLINE=1" in inference["environment"]
  assert "HF_HUB_OFFLINE=1" in compose["services"]["reranker"]["environment"]
  assert set(compose["services"]) == {"inference", "reranker", "knowledge-service"}
  assert compose["services"]["knowledge-service"]["depends_on"] == {
    "inference": {"condition": "service_healthy"},
    "reranker": {"condition": "service_healthy"},
  }
  assert compose["networks"]["application"]["external"] is True


def test_generic_deploy_has_manifest_bound_rollback_state():
  deploy_script = (ROOT / "deploy" / "generic" / "deploy.sh").read_text(encoding="utf-8")

  assert "active-release-manifest.json" in deploy_script
  assert "rollback-release-manifest.json" in deploy_script
  assert "docker compose" in deploy_script
  assert "up -d --remove-orphans --wait" in deploy_script


def test_local_core_compose_is_opt_in_and_keeps_auth_and_model_checks():
  import re
  import subprocess
  import json

  base = ROOT / "compose.yaml"
  overlay = ROOT / "deploy/local/compose.core.yaml"
  required = re.findall(r"\$\{([A-Z0-9_]+):\?", base.read_text())
  sample = dict(line.split("=", 1) for line in (ROOT / ".env.example").read_text().splitlines()
                if line and not line.startswith("#") and "=" in line)
  env = {key: sample.get(key) or ("512m" if key.endswith("MEMORY_LIMIT") else "1" if key.endswith(("LIMIT", "THREADS")) else "/tmp/placeholder") for key in required}
  rendered = subprocess.run(
    ["docker", "compose", "--env-file", ".env.example", "-f", str(base), "-f", str(overlay),
     "config", "--format", "json"], cwd=ROOT, env=env, text=True, capture_output=True, check=False,
  )
  assert rendered.returncode == 0, rendered.stderr
  services = json.loads(rendered.stdout)["services"]
  assert set(services) == {"api-service", "mongodb", "web", "gateway", "oauth2-proxy",
                           "identity-service", "identity-db", "identity-admin-bootstrap",
                           "audit-volume-init", "ai-service", "classifier-service"}
  assert {name for name, spec in services.items() if spec.get("ports")} == {"gateway"}
  assert services["ai-service"]["environment"]["KNOWLEDGE_SERVICE_URL"] == "http://classifier-service:8000"
  assert services["classifier-service"]["environment"]["LOCAL_MODEL_REQUIRE_EVALUATION"] == "true"
  assert services["api-service"]["environment"]["AUTH_MODE"] == "oidc"
