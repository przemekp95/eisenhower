from __future__ import annotations

from typing import Protocol

from .models import (
  ChunkRecord,
  GenerationRequest,
  KnowledgeAnswerRequest,
  RetrievalHit,
  RetrievalQuery,
  SourceDocument,
)
from ..generation.models import GenerationResult, KnowledgeAnswerResult


class Retriever(Protocol):
  def retrieve(self, query: RetrievalQuery) -> list[RetrievalHit]: ...


class KnowledgeReviewer(Protocol):
  def review(self, question: str, passages: tuple[str, ...]) -> str: ...

  def is_procedure_record(self, excerpt: str) -> bool: ...

  def supports(self, question: str, answer: str, excerpt: str, others: tuple[str, ...]) -> bool: ...

  def sufficiency_check(self, question: str, quote: str, passage: str) -> bool: ...


class EmbeddingProvider(Protocol):
  @property
  def version(self) -> str: ...

  def embed(self, texts: list[str]) -> list[list[float]]: ...


class GenerationProvider(Protocol):
  def generate(self, request: GenerationRequest) -> GenerationResult: ...

  def answer(self, request: KnowledgeAnswerRequest) -> KnowledgeAnswerResult: ...


class IngestionPort(Protocol):
  def replace_documents(
    self,
    documents: list[SourceDocument],
    chunks: list[ChunkRecord],
    vectors: list[list[float]],
  ) -> None: ...

  def tombstone(
    self,
    document_id: str,
    tenant_id: str,
    content_version: str,
    *,
    source_sequence: int,
  ) -> None: ...

  def projected_chunks(self, document_id: str, tenant_id: str) -> set[tuple[str, str, str]]: ...


class ChunkingEngine(Protocol):
  """Framework-neutral boundary for mapping canonical documents to projection records."""

  @property
  def version(self) -> str: ...

  def build(self, document: SourceDocument, *, embedding_version: str) -> list[ChunkRecord]: ...


class FallbackClassifier(Protocol):
  def classify_task(self, task: str, use_rag: bool = False) -> dict: ...
