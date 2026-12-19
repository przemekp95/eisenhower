"""Local TASK-050 verifier profiles. Only explicitly admitted versions can run."""
from dataclasses import dataclass
from hashlib import file_digest
import json
import os
import re
from pathlib import Path
import subprocess

import httpx

from .errors import InvalidGenerationOutput


@dataclass(frozen=True)
class VerifierProfile:
  model: str
  revision: str
  prompt: str
  admitted: bool

  @property
  def identity(self):
    return f"{self.model}@{self.revision}"


GUFO = VerifierProfile("Qwen4-35B-A3B-Gufo", "3260a77d6f04ad2a5b227b1915b6a1d148140fad", "3.6.0", True)
HISTORICAL = VerifierProfile("Qwen/Qwen3-4B-Instruct-2507", "cdbee75f17c01a7cc42f958dc650907174af0554",
                             "1.0.0", False)
PROFILES = (HISTORICAL, GUFO)
PAIRED_SCHEMA = "task050-llm-inclusive-v4"
ENGINE_REVISION = "37f2000f4a46aea9a63e481c1fa26c7b014d4f21"
RELEASE_IMAGE = os.environ.get("GUFO_QUALIFICATION_IMAGE_ID")
URL = "http://127.0.0.1:18336/api/v1" if RELEASE_IMAGE is not None else "http://127.0.0.1:18335/api/v1"
REPO = "unsloth/Qwen4-35B-A3B-GGUF"
QUANT = "UD-Q4_K_XL"
IMAGE = "ghcr.io/gufo-org/toolboxes/gufo-runtime@sha256:5879bce86eafb25d8fcd2e60098461487b44084f5d31fd932ebf772038e7afec"
SHARDS = (
  "df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6",
  "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4",
)


EXTRACTIVE_PROMPTS = ("3.0.0", "3.1.0", "3.2.0", "3.3.0", "3.4.0", "3.5.0", GUFO.prompt, "3.7.0")
SOURCE_EFFORT = "minimal"
SOURCE_TOKENS = 4096


def profile_evidence():
  return {"backend": IMAGE if RELEASE_IMAGE is None else RELEASE_IMAGE, "quantization": QUANT, "weight_sha256": list(SHARDS),
          "prompt_version": GUFO.prompt, "reasoning_effort": "xhigh", "thinking": True,
          "source_effort": SOURCE_EFFORT, "source_max_tokens": SOURCE_TOKENS,
          "selector_and_sufficiency_zero_reasoning_retry": "once-xhigh",
          "record_integrity": "scalar-bindings-v1",
          "sufficiency": "citation-only-procedure-scope-v6",
          "input_accounting": "utf8-byte-budget-v1"}


def qualification_key():
  if RELEASE_IMAGE is None:
    return "local-only"
  key = os.environ.get("GUFO_QUALIFICATION_KEY")
  if not key:
    raise ValueError("Missing Gufo qualification credential")
  return key


def verify_release(runtime, image, head):
  labels = runtime["Config"]["Labels"]
  if (not re.fullmatch(r"sha256:[0-9a-f]{64}", image) or runtime["Image"] != image
      or not re.fullmatch(r"[0-9a-f]{40}", head) or labels.get("org.opencontainers.image.revision") != head):
    raise ValueError("Gufo release SHA mismatch")
  if (labels.get("org.gufo.engine.revision") != ENGINE_REVISION or labels.get("org.gufo.bytes.version") != "1.11.1"
      or runtime["Path"] != "/usr/local/bin/gufo-private" or runtime["Args"] or not runtime["State"]["Running"]):
    raise ValueError("Gufo engine identity mismatch")
  if runtime["NetworkSettings"]["Ports"] != {"18335/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18336"}]}:
    raise ValueError("Gufo release identity mismatch")
  mount, = runtime["Mounts"]
  root = Path(mount["Source"])
  if mount["RW"] or mount["Destination"] != "/mnt/models" or root.name != GUFO.revision:
    raise ValueError("Gufo release mount mismatch")
  for path, digest in zip(sorted((root / QUANT).glob("*.gguf")), SHARDS, strict=True):
    with path.open("rb") as stream:
      if file_digest(stream, "sha256").hexdigest() != digest:
        raise ValueError("Gufo weight identity mismatch")


def verify_runtime(profile):
  if RELEASE_IMAGE is not None:
    if profile != GUFO:
      raise ValueError("Gufo runtime identity mismatch")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=10).strip()
    runtime, = json.loads(subprocess.check_output(
      ["docker", "container", "inspect", "eisenhower-gufo-qualification"], timeout=15))
    verify_release(runtime, RELEASE_IMAGE, head)
    subprocess.run(["docker", "exec", runtime["Id"], "/usr/local/bin/gufo-private", "probe"],
                   check=True, timeout=15)
    warm_up()
    return
  with httpx.Client(base_url=URL, trust_env=False, timeout=30) as client:
    info = client.get("system-info").raise_for_status().json()
    backend = info["recipes"]["gufo"]["backends"]["rocm"]
    model = client.get("models/" + profile.model).raise_for_status().json()
  if profile != GUFO or backend["state"] != "installed" or backend["download_filename"] != IMAGE:
    raise ValueError("Gufo runtime identity mismatch")
  if (model["id"] != profile.model or model["recipe"] != "gufo" or not model["downloaded"]
      or model["checkpoint"] != f"{REPO}:{QUANT}" or model["context_length"] < 32768):
    raise ValueError("Gufo runtime identity mismatch")
  root = Path(info["model_storage"]["path"]) / ("models--" + REPO.replace("/", "--"))
  registry = json.loads((root / ".lemonade_registry.json").read_text())
  main = registry["processed_models"][profile.model]["checkpoints"]["main"]
  if main["snapshot_id"] != profile.revision or main["selection"] != "main=" + model["checkpoint"]:
    raise ValueError("Gufo checkpoint identity mismatch")
  shards = sorted((root / "snapshots" / profile.revision / QUANT).glob("*.gguf"))
  for path, digest in zip(shards, SHARDS, strict=True):
    with path.open("rb") as stream:
      if file_digest(stream, "sha256").hexdigest() != digest:
        raise ValueError("Gufo weight identity mismatch")
  warm_up()
  verify_mounts(shards)


def verify_mounts(shards):
  container = "lemonade-18335-gufo-rocm-" + GUFO.model
  raw = subprocess.check_output(
    ["docker", "container", "inspect", "--format", "{{json .Config.Image}} {{json .Mounts}}", container],
    text=True, timeout=15)
  image, mounts = raw.split(" ", 1)
  actual = {item["Destination"]: item["Source"] for item in json.loads(mounts) if not item["RW"]}
  if json.loads(image) != IMAGE or any(actual.get("/mnt/models/" + path.name) != str(path)
                                        for path in shards):
    raise ValueError("Running Gufo image or weight mount mismatch")


def warm_up():
  """Synthetic readiness check outside the packet and timed measurement."""
  with gufo_client() as client:
    response = client.post(URL + "/chat/completions", timeout=660, json={
      "model": GUFO.model, "temperature": 0, "max_tokens": 2048, "seed": 53,
      "messages": [{"role": "user", "content": "Return JSON with ready set to true."}],
      "response_format": {"type": "json_schema", "json_schema": {
        "name": "ready", "strict": True, "schema": {"type": "object",
          "properties": {"ready": {"type": "boolean"}}, "required": ["ready"],
          "additionalProperties": False}}},
    })
    choice, = response.raise_for_status().json()["choices"]
    if choice["finish_reason"] != "stop" or json.loads(choice["message"]["content"]).get("ready") is not True:
      raise ValueError("Gufo readiness probe failed")


class ByteBudget:
  """Conservative UTF-8 byte accounting plus chat framing for the pinned GGUF."""
  @staticmethod
  def count_text(text):
    return len(text.encode("utf-8"))

  def count_messages(self, messages):
    return 256 + sum(self.count_text(message["content"]) for message in messages)


class ZeroReasoning(ValueError):
  """A completed response explicitly reports zero reasoning tokens."""


def _check_response(response):
  if response.is_success:
    response.read()
    body = response.json()
    if body.get("model") != GUFO.model:
      raise ValueError("Gufo response identity mismatch")
    tokens = body.get("usage", {}).get("completion_tokens_details", {}).get("reasoning_tokens")
    if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens == 0:
      choice, = body["choices"]
      if (choice["finish_reason"] == "stop"
          and not any(part.get("error") or part.get("truncated") or part.get("refusal")
                      for part in (body, choice, choice["message"]))):
        raise ZeroReasoning("Zero Gufo reasoning tokens")
    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens <= 0:
      raise ValueError("Missing Gufo reasoning evidence")


class GufoClient(httpx.Client):
  def post(self, url, *, json, **kwargs):
    payload = dict(json, reasoning_effort="xhigh", chat_template_kwargs={"enable_thinking": True})
    schema = json.get("response_format", {}).get("json_schema", {}).get("schema", {})
    stage = {"SourceSelection": "selector", "ProcedureReview": "sufficiency",
             "SufficiencyDecision": "sufficiency"}.get(schema.get("title"))
    if not stage or json.get("max_tokens") != SOURCE_TOKENS:
      return super().post(url, json=payload, **kwargs)
    payload.update(reasoning_effort=SOURCE_EFFORT)
    try:
      return super().post(url, json=payload, **kwargs)
    except ZeroReasoning:
      # Discard the first result. Retry only this read-only call, with all
      # response hooks and downstream schema/evidence checks still active.
      payload.update(reasoning_effort="xhigh")
      try:
        response = super().post(url, json=payload, **kwargs)
      except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        raise InvalidGenerationOutput("Gufo retry failed validation", detail={
          "stage": stage, "attempts": 2, "first_failure": "zero_reasoning",
          "error": type(error).__name__,
        }) from error
      response.extensions["gufo_attempts"] = 2
      return response
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
      raise InvalidGenerationOutput("Gufo response failed validation", detail={
        "stage": stage, "attempts": 1, "error": type(error).__name__,
      }) from error


def gufo_client(*, transport=None):
  headers = {"Authorization": f"Bearer {qualification_key()}"} if RELEASE_IMAGE is not None else {}
  return GufoClient(headers=headers, transport=transport, trust_env=False, timeout=httpx.Timeout(120, connect=5),
                      event_hooks={"response": [_check_response]})
