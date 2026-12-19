from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from ipaddress import ip_address
from threading import Lock
from time import monotonic
from urllib.parse import urlparse

import httpx

from ..generation.models import (
  ClassificationOutput,
  GenerationResult,
  SourceSelection,
  KnowledgeAnswerDecision,
  KnowledgeAnswerClaim,
  KnowledgeAnswerOutput,
  KnowledgeAnswerResult,
  KnowledgeGroundedAnswer,
)
from ..generation.registry import PromptRegistry
from ..generation.renderer import PromptRenderer
from .errors import (
  GenerationProviderError,
  GenerationProviderUnavailable,
  InvalidGenerationOutput,
)
from .procedure_lookup import procedure_lookup
from .gufo_profile import EXTRACTIVE_PROMPTS
from .identifiers import identifiers
from .models import (
  GenerationRequest,
  KnowledgeAnswerRequest,
  ReviewedAnswerRequest,
  RetrievalHit,
)
from .ports import EmbeddingProvider


class MiniLMEmbeddingProvider:
  def __init__(self, local_model, *, version: str):
    self.local_model = local_model
    self._version = version

  @property
  def version(self) -> str:
    return self._version

  def embed(self, texts: list[str]) -> list[list[float]]:
    return [[float(value) for value in self.local_model.encode_text(text)] for text in texts]


class SentenceTransformerEmbeddingProvider:
  def __init__(
    self,
    model_name: str,
    *,
    revision: str,
    version: str,
    device: str | None = None,
    model_factory=None,
  ):
    if not model_name or not revision or not version:
      raise ValueError("embedding model, revision and version are required")
    if model_factory is None:
      from sentence_transformers import SentenceTransformer

      model_factory = SentenceTransformer
    self.model = model_factory(model_name, revision=revision, device=device)
    self._version = version

  @property
  def version(self) -> str:
    return self._version

  def embed(self, texts: list[str]) -> list[list[float]]:
    encoded = self.model.encode(
      texts,
      normalize_embeddings=True,
      convert_to_numpy=True,
      show_progress_bar=False,
    )
    rows = encoded.tolist() if hasattr(encoded, "tolist") else encoded
    return [[float(value) for value in row] for row in rows]


def is_private_service_url(base_url: str, *, allowed_hosts: tuple[str, ...] = ()) -> bool:
  parsed = urlparse(base_url)
  if parsed.scheme not in {"http", "https"} or not parsed.hostname:
    return False
  if any(("@" in parsed.netloc, bool(parsed.query), bool(parsed.fragment))):
    return False
  hostname = parsed.hostname.lower()
  normalized_allowed = {host.strip().lower().rstrip(".") for host in allowed_hosts if host.strip()}
  if hostname.rstrip(".") in normalized_allowed:
    return True
  if hostname in {"localhost", "127.0.0.1", "::1"}:
    return True
  try:
    return ip_address(hostname).is_private
  except ValueError:
    return "." not in hostname or hostname.endswith((".internal", ".local"))


def _classification_contract_schema(base_schema: dict, *, require_grounding: bool) -> dict:
  definitions = base_schema.pop("$defs", {})
  classified = []
  for urgent, important, quadrant in (
    (True, True, 0),
    (True, False, 1),
    (False, True, 2),
    (False, False, 3),
  ):
    branch = deepcopy(base_schema)
    branch["properties"]["status"] = {"const": "classified"}
    branch["properties"]["urgent"] = {"const": urgent}
    branch["properties"]["important"] = {"const": important}
    branch["properties"]["quadrant"] = {"const": quadrant}
    branch["properties"]["confidence"] = {
      "maximum": 1.0,
      "minimum": 0.0,
      "type": "number",
    }
    branch["properties"]["no_answer_reason"] = {"type": "null"}
    if require_grounding:
      branch["properties"]["citations"]["minItems"] = 1
      branch["properties"]["evidence"]["minItems"] = 1
    classified.append(branch)

  abstention = deepcopy(base_schema)
  abstention["properties"]["status"] = {"const": "insufficient_evidence"}
  for field in ("urgent", "important", "quadrant", "confidence"):
    abstention["properties"][field] = {"type": "null"}
  abstention["properties"]["no_answer_reason"] = {"minLength": 1, "type": "string"}
  abstention["properties"]["citations"]["maxItems"] = 0
  abstention["properties"]["evidence"]["maxItems"] = 0
  return {"$defs": definitions, "oneOf": [*classified, abstention]}


def _knowledge_answer_contract_schema(base_schema: dict, *, require_grounding: bool) -> dict:
  definitions = base_schema.pop("$defs", {})
  answered = deepcopy(base_schema)
  answered["properties"]["status"] = {"const": "answered"}
  answered["properties"]["answer"] = {"minLength": 1, "type": "string"}
  answered["properties"]["no_answer_reason"] = {"const": "none"}
  if require_grounding:
    answered["properties"]["claims"]["minItems"] = 1
    answered["properties"]["citations"]["minItems"] = 1

  abstention = deepcopy(base_schema)
  abstention["properties"]["status"] = {"const": "insufficient_evidence"}
  abstention["properties"]["answer"] = {"type": "null"}
  abstention["properties"]["claims"]["maxItems"] = 0
  abstention["properties"]["citations"]["maxItems"] = 0
  abstention["properties"]["no_answer_reason"] = {
    "enum": [
      "insufficient_context",
      "conflicting_context",
      "unsupported_query",
      "prompt_injection_detected",
    ],
    "type": "string",
  }
  return {"$defs": definitions, "oneOf": [answered, abstention]}


class OpenAICompatibleGenerationProvider:
  def __init__(
    self,
    *,
    base_url: str,
    api_key: str,
    prompt_registry: PromptRegistry,
    prompt_renderer: PromptRenderer,
    prompt_id: str,
    prompt_version: str,
    knowledge_prompt_id: str = "knowledge-answer",
    knowledge_prompt_version: str = "1.0.0",
    allowed_hosts: tuple[str, ...] = (),
    connect_timeout_seconds: float = 2.0,
    read_timeout_seconds: float = 15.0,
    write_timeout_seconds: float = 5.0,
    pool_timeout_seconds: float = 1.0,
    client: httpx.Client | None = None,
  ):
    if not is_private_service_url(base_url, allowed_hosts=allowed_hosts):
      raise ValueError("Inference provider must use a fixed private-network endpoint")
    if not api_key:
      raise ValueError("Inference provider service API key is required")
    self.base_url = base_url.rstrip("/")
    self.api_key = api_key
    self.prompt_registry = prompt_registry
    self.prompt_renderer = prompt_renderer
    self.prompt_id = prompt_id
    self.prompt_version = prompt_version
    self.knowledge_prompt_id = knowledge_prompt_id
    self.knowledge_prompt_version = knowledge_prompt_version
    self.client = client or httpx.Client(
      timeout=httpx.Timeout(
        connect=connect_timeout_seconds,
        read=read_timeout_seconds,
        write=write_timeout_seconds,
        pool=pool_timeout_seconds,
      ),
      follow_redirects=False,
    )

  def generate(self, request: GenerationRequest) -> GenerationResult:
    spec = self.prompt_registry.get(self.prompt_id, self.prompt_version, request.language)
    output, rendered = self._complete(request, spec, ClassificationOutput)
    return GenerationResult(
      output=output,
      execution_id=rendered.execution_id,
      prompt_id=spec.prompt_id,
      prompt_version=spec.prompt_version,
      language=spec.language,
      model_id=spec.model_id,
      model_revision=spec.model_revision,
      schema_version=spec.output_schema_version,
      input_tokens=rendered.input_tokens,
      context_chunk_ids=list(rendered.allowed_chunk_ids),
    )

  def answer(self, request: KnowledgeAnswerRequest) -> KnowledgeAnswerResult:
    spec = self.prompt_registry.get(
      self.knowledge_prompt_id,
      self.knowledge_prompt_version,
      request.language,
    )
    if spec.prompt_version in EXTRACTIVE_PROMPTS:
      output, rendered = self._extract_records(request, spec)
    else:
      output, rendered = self._single_answer(request, spec)
    return KnowledgeAnswerResult(
      output=output,
      execution_id=rendered.execution_id,
      prompt_id=spec.prompt_id,
      prompt_version=spec.prompt_version,
      language=spec.language,
      model_id=spec.model_id,
      model_revision=spec.model_revision,
      schema_version=spec.output_schema_version,
      input_tokens=rendered.input_tokens if rendered.allowed_chunk_ids else 0,
      context_chunk_ids=list(rendered.allowed_chunk_ids),
    )

  def _extract_records(self, request, spec):
    selection, rendered, hits, required = self._select_records(request, spec)
    return self._selected_output(selection, rendered, hits, required)

  def _select_records(self, request, spec):
    required = identifiers(request.task)
    hits = {hit.chunk_id: hit for hit in request.context}
    if len(hits) != len(request.context):
      raise InvalidGenerationOutput("Ambiguous chunk identity")
    located = procedure_lookup(request.task, request.context)
    if located is not None:
      local = request.model_copy(update={"context": located})
      rendered = self.prompt_renderer.render(spec, local, output_model=SourceSelection)
      rendered = replace(rendered, input_tokens=0)
      selection = SourceSelection(sources=list(rendered.allowed_chunk_ids))
    elif isinstance(request, ReviewedAnswerRequest):
      rendered = self.prompt_renderer.render(spec, request, output_model=SourceSelection)
      if set(rendered.allowed_chunk_ids) != set(hits):
        raise InvalidGenerationOutput("Incomplete reviewed context")
      rendered = replace(rendered, input_tokens=0)
      try:
        selection = SourceSelection(sources=sorted(hits))
      except ValueError as error:
        raise InvalidGenerationOutput("Reviewed context exceeds citation limit") from error
    else:
      selection, rendered = self._select_facts(request, spec, required)
    return selection, rendered, hits, required

  def _select_facts(self, request, spec, required):
    if required:
      context = [hit for hit in request.context if required.intersection(identifiers(hit.text))]
      request = request.model_copy(update={"context": context})
    return self._complete(request, spec, SourceSelection)

  @staticmethod
  def _selected_output(selection, rendered, hits, required):
    if not selection or not selection.sources:
      return KnowledgeAnswerOutput(status="insufficient_evidence",
                                   no_answer_reason="insufficient_context"), rendered
    ids = selection.sources
    if len(set(ids)) != len(ids) or not set(ids) <= set(rendered.allowed_chunk_ids):
      raise InvalidGenerationOutput("Unknown or duplicate source")
    texts = [hits[key].text for key in ids]
    if not required <= set().union(*(identifiers(text) for text in texts)):
      raise InvalidGenerationOutput("Incomplete source selection")
    try:
      claims = [KnowledgeAnswerClaim(statement=hits[key].text, citation_ids=[key]) for key in ids]
      return KnowledgeAnswerOutput(status="answered", answer="\n".join(texts), claims=claims,
                                   citations=ids, no_answer_reason="none"), rendered
    except ValueError as error:
      raise InvalidGenerationOutput("Invalid extractive answer") from error

  def _single_answer(self, request, spec):
    required = identifiers(request.task)
    # The single-citation prompt sees passage text, not the document title.
    if required:
      request = request.model_copy(update={
        "context": [hit for hit in request.context if required <= identifiers(hit.text)],
      })
    decision, rendered = self._complete(request, spec, KnowledgeAnswerDecision)
    grounded = None
    if decision is not None and decision.status == "answered":
      grounded, answer_prompt = self._complete(request, spec, KnowledgeGroundedAnswer)
      if grounded is not None:
        rendered = answer_prompt
    if grounded is None:
      output = KnowledgeAnswerOutput(
        status="insufficient_evidence",
        answer=None,
        claims=[],
        citations=[],
        no_answer_reason="insufficient_context",
      )
    else:
      output = KnowledgeAnswerOutput(
        status="answered",
        answer=grounded.answer,
        claims=[KnowledgeAnswerClaim(
          statement=grounded.answer,
          citation_ids=[grounded.citation_id],
        )],
        citations=[grounded.citation_id],
        no_answer_reason="none",
      )
    return output, rendered

  def _complete(self, request, spec, output_model):
    rendered = self.prompt_renderer.render(spec, request, output_model=output_model)
    if isinstance(request, KnowledgeAnswerRequest) and not rendered.allowed_chunk_ids:
      return None, rendered
    if output_model is SourceSelection:
      visible = {hit.chunk_id: hit for hit in request.context if hit.chunk_id in rendered.allowed_chunk_ids}
      if not identifiers(request.task) <= set().union(*(identifiers(hit.text) for hit in visible.values())):
        return None, rendered
    generation = spec.generation_config
    output_schema = deepcopy(output_model.model_json_schema())
    delta_requested = (
      request.known_state is not None
      or request.previous_output_statements is not None
      or request.freshness_requirement == "current_world_required"
    )
    if output_model is ClassificationOutput and not delta_requested:
      output_schema["properties"]["information_delta"] = {"type": "null"}
    allowed_chunk_ids = list(rendered.allowed_chunk_ids)
    if output_model is SourceSelection:
      output_schema["properties"]["sources"]["items"] = {"type": "string", "enum": allowed_chunk_ids}
    if allowed_chunk_ids and output_model in {
      ClassificationOutput,
      KnowledgeAnswerOutput,
      KnowledgeGroundedAnswer,
    }:
      if output_model is KnowledgeGroundedAnswer:
        # The decoder treats the nonblank search pattern as a full match,
        # limiting answers to one character. Keep Pydantic validation below.
        output_schema["properties"]["answer"].pop("pattern", None)
        output_schema["properties"]["citation_id"] = {
          "enum": allowed_chunk_ids,
          "type": "string",
        }
      else:
        output_schema["properties"]["citations"].update({
          "items": {"enum": allowed_chunk_ids, "type": "string"},
        })
      if output_model is ClassificationOutput:
        output_schema["$defs"]["Evidence"]["properties"]["chunk_id"] = {
          "enum": allowed_chunk_ids,
          "type": "string",
        }
      elif output_model is KnowledgeAnswerOutput:
        output_schema["$defs"]["KnowledgeAnswerClaim"]["properties"][
          "citation_ids"
        ]["items"] = {"enum": allowed_chunk_ids, "type": "string"}
    if output_model is ClassificationOutput:
      output_schema = _classification_contract_schema(
        output_schema,
        require_grounding=bool(allowed_chunk_ids),
      )
    elif output_model is KnowledgeAnswerOutput:
      output_schema = _knowledge_answer_contract_schema(
        output_schema,
        require_grounding=bool(allowed_chunk_ids),
      )
    payload = {
      "model": spec.model_id,
      "temperature": generation.temperature,
      "top_p": generation.top_p,
      "n": generation.n,
      "max_tokens": generation.max_tokens,
      "messages": list(rendered.messages),
      "response_format": {
        "type": "json_schema",
        "json_schema": {
          "name": spec.output_schema_id,
          "strict": True,
          "schema": output_schema,
        },
      },
    }
    if generation.seed is not None:
      payload["seed"] = generation.seed
    try:
      response = self.client.post(
        f"{self.base_url}/chat/completions",
        headers={"Authorization": f"Bearer {self.api_key}"},
        json=payload,
      )
      response.raise_for_status()
    except httpx.TimeoutException as error:
      raise GenerationProviderUnavailable(
        "Inference provider request timed out",
        reason="generation_timeout",
      ) from error
    except httpx.RequestError as error:
      raise GenerationProviderUnavailable(
        "Inference provider connection failed",
        reason="generation_connection_error",
      ) from error
    except httpx.HTTPStatusError as error:
      if error.response.status_code == 429:
        raise GenerationProviderUnavailable(
          "Inference provider rate limited the request",
          reason="generation_rate_limited",
        ) from error
      if error.response.status_code >= 500:
        raise GenerationProviderUnavailable(
          "Inference provider returned a server error",
          reason="generation_server_error",
        ) from error
      raise InvalidGenerationOutput("Inference provider rejected the generation contract") from error
    finish_reason = None
    try:
      body = response.json()
      choice = body["choices"][0]
      content = choice["message"]["content"]
      finish_reason = choice.get("finish_reason")
      if output_model is SourceSelection and finish_reason != "stop":
        raise ValueError("Incomplete source selection")
      output = output_model.model_validate_json(content)
      allowed = set(rendered.allowed_chunk_ids)
      if output_model in {ClassificationOutput, KnowledgeAnswerOutput} and any(
        chunk_id not in allowed for chunk_id in output.citations
      ):
        raise ValueError("Generated citation is outside the rendered context")
      if output_model is ClassificationOutput and any(
        item.chunk_id not in allowed for item in output.evidence
      ):
        raise ValueError("Generated evidence is outside the rendered context")
      if output_model is KnowledgeAnswerOutput and any(
        citation_id not in allowed
        for claim in output.claims
        for citation_id in claim.citation_ids
      ):
        raise ValueError("Generated claim citation is outside the rendered context")
      if (
        output_model is KnowledgeGroundedAnswer
        and output.citation_id not in allowed
      ):
        raise ValueError("Generated answer citation is outside the rendered context")
      if output_model is SourceSelection and response.extensions.get("gufo_attempts") == 2:
        rendered = replace(rendered, input_tokens=2 * rendered.input_tokens)
      return output, rendered
    except (KeyError, IndexError, TypeError, ValueError) as error:
      raise InvalidGenerationOutput(
        "invalid inference provider output",
        detail={
          "stage": ("decision" if output_model is KnowledgeAnswerDecision
                    else "grounded_answer"),
          "finish_reason": finish_reason,
          "reason": type(error).__name__,
        },
      ) from error

# Compatibility import for existing opt-in live-vLLM checks. Application code uses
# the vendor-neutral name above; vLLM remains one OpenAI-compatible implementation.
VLLMGenerationProvider = OpenAICompatibleGenerationProvider


class CircuitBreakerGenerationProvider:
  def __init__(self, provider, *, failure_threshold: int = 3, reset_seconds: float = 30.0):
    if failure_threshold < 1 or reset_seconds <= 0:
      raise ValueError("Circuit-breaker limits must be positive")
    self.provider = provider
    self.knowledge_prompt_version = getattr(provider, "knowledge_prompt_version", None)
    self.failure_threshold = failure_threshold
    self.reset_seconds = reset_seconds
    self.failures = 0
    self.opened_at: float | None = None
    self._half_open_probe = False
    self._lock = Lock()

  def status(self) -> dict[str, str | int]:
    with self._lock:
      state = "half_open" if self._half_open_probe else "open" if self.opened_at is not None else "closed"
      return {"state": state, "failures": self.failures}

  def generate(self, request: GenerationRequest) -> GenerationResult:
    return self._call("generate", request)

  def answer(self, request: KnowledgeAnswerRequest) -> KnowledgeAnswerResult:
    return self._call("answer", request)

  def _call(self, method: str, request):
    with self._lock:
      if self.opened_at is not None:
        if monotonic() - self.opened_at < self.reset_seconds or self._half_open_probe:
          raise GenerationProviderUnavailable(
            "generation circuit breaker is open",
            reason="generation_circuit_open",
          )
        self._half_open_probe = True
    try:
      result = getattr(self.provider, method)(request)
      with self._lock:
        # A local refusal gives no evidence that the remote provider recovered.
        if not (isinstance(result, KnowledgeAnswerResult) and result.input_tokens == 0):
          self.failures = 0
          self.opened_at = None
        self._half_open_probe = False
      return result
    except GenerationProviderError:
      with self._lock:
        self.failures += 1
        if self.failures >= self.failure_threshold or self._half_open_probe:
          self.opened_at = monotonic()
        self._half_open_probe = False
      raise
