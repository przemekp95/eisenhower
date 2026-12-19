"""Private, explicitly selected TASK-050 runtime."""
from ..generation.registry import PromptRegistry
from ..generation.renderer import PromptRenderer
from .adapters import CircuitBreakerGenerationProvider
from .gufo_profile import ByteBudget, GUFO, REPO, gufo_client
from .gufo_sufficiency import VerifiedGufoProvider
from .task049_evaluation import build_formal_candidates
from .task050_path import CANDIDATE, TOP_K, runtime_path


STRATEGY = "hybrid-gufo-v36"
ENDPOINT = "http://gufo-server:18335/api/v1"


def build_retriever(settings, dense, lexical, reranker):
  candidates, _ = build_formal_candidates(dense, lexical, reranker)
  retriever = candidates[CANDIDATE]
  runtime_path(CANDIDATE, retriever, settings.rag_embedding_model_name, settings.rag_embedding_model_revision, TOP_K)
  return retriever


def build_provider(settings):
  if not settings.inference_api_key:
    raise ValueError("Gufo requires authentication")
  if (settings.inference_base_url != ENDPOINT
      or settings.inference_model != GUFO.model or settings.knowledge_prompt_id != "knowledge-answer"
      or settings.knowledge_prompt_version != GUFO.prompt or settings.rag_knowledge_review != "off"):
    raise ValueError("Gufo requires the qualified private v36 profile")
  registry = PromptRegistry.load_directory(settings.prompt_artifact_dir / "knowledge-answer" / GUFO.prompt)
  for language in ("pl", "en"):
    spec = registry.get("knowledge-answer", GUFO.prompt, language)
    if (spec.model_id, spec.model_revision, spec.tokenizer_id, spec.tokenizer_revision) != (
        GUFO.model, GUFO.revision, REPO, GUFO.revision):
      raise ValueError("Gufo prompt identity mismatch")
  client = gufo_client()
  client.headers["Authorization"] = f"Bearer {settings.inference_api_key}"
  provider = VerifiedGufoProvider(
    base_url=settings.inference_base_url, api_key=settings.inference_api_key, client=client,
    knowledge_prompt_version=GUFO.prompt, prompt_registry=registry, prompt_renderer=PromptRenderer(ByteBudget()),
    prompt_id="knowledge-answer", prompt_version=GUFO.prompt,
  )
  return CircuitBreakerGenerationProvider(
    provider, failure_threshold=settings.inference_circuit_failure_threshold,
    reset_seconds=settings.inference_circuit_reset_seconds,
  )
