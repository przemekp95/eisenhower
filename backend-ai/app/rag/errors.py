class GenerationProviderError(RuntimeError):
  """Expected generation-provider failure that may safely trigger fallback."""

  default_reason = "generation_unavailable"

  def __init__(self, message: str, *, reason: str | None = None,
               detail: dict | None = None):
    super().__init__(message)
    self.reason = reason or self.default_reason
    # Bounded diagnostic context (stage, finish_reason, validation error) so a
    # failed qualification run stays triageable without re-running it. Never
    # carries raw model output or request data.
    self.detail = detail


class GenerationProviderUnavailable(GenerationProviderError):
  """The generation provider could not serve the request."""


class InvalidGenerationOutput(GenerationProviderError):
  """The provider response violated the structured generation contract."""

  default_reason = "invalid_generation_output"


class ProjectionUnavailable(RuntimeError):
  """The vector projection could not complete because its runtime was unavailable."""


class RerankerUnavailable(RuntimeError):
  """The required default retrieval reranker could not safely serve the request."""

  reason = "reranker_unavailable"


class ConflictReviewUnavailable(RerankerUnavailable):
  """A competing passage could not be checked safely."""

  reason = "conflict_review_unavailable"


class ConflictReviewIncomplete(ConflictReviewUnavailable):
  """The verifier exhausted its response budget."""

  reason = "conflict_review_incomplete"
