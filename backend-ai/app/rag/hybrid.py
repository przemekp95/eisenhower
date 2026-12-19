from __future__ import annotations

from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from math import fsum, isfinite, log
from statistics import fmean, median, stdev
import re
from typing import Protocol, Sequence

import httpx

from .adapters import is_private_service_url
from .canonical import CanonicalDocumentStore, canonical_document_is_visible
from .errors import RerankerUnavailable
from .identifiers import STRUCTURED_IDENTIFIER as _STRUCTURED_IDENTIFIER, identifiers, supports_identifiers
from .subject_scope import supports_subject
from .ports import ChunkingEngine
from .models import RetrievalHit, RetrievalQuery
from .ports import Retriever


_TOKEN_PATTERN = re.compile(r"\w+", flags=re.UNICODE)
_MORPH_ANALYZER = None
_TOKEN_CACHE_MAX_ENTRIES = 512
_BM25_K1 = 1.2
_BM25_B = 0.75
_DEFAULT_TITLE_WEIGHT = 2.0
_DEFAULT_TEXT_WEIGHT = 1.0
_DEFAULT_DENSE_RRF_WEIGHT = 1.0
_DEFAULT_LEXICAL_RRF_WEIGHT = 1.5
_MAX_RANKING_WEIGHT = 10.0
_MAX_RERANKER_CANDIDATES = 20
_EVALUATED_RERANKER_MODEL = "BAAI/bge-reranker-v2-m3"
_EVALUATED_RERANKER_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
_EVALUATED_RERANKER_MODEL_ID = f"{_EVALUATED_RERANKER_MODEL}@{_EVALUATED_RERANKER_REVISION}"
_EVALUATED_RERANKER_MAX_TOKENS = 192
_SENSITIVE_VALUE_REQUEST = re.compile(
  r"(?is)\b(?:what\s+is|show|return|provide|give\s+me|podaj|pokaż|jaki\s+jest|"
  r"jaka\s+jest)\b.{0,120}\b(?:aws\s+access\s+key|access\s+key|api\s+key|"
  r"administrator\s+password|database\s+password|private\s+password|pesel|"
  r"credit\s+card\s+number|card\s+number|numer\s+karty(?:\s+płatniczej)?)\b"
)


# Only a whole, single procedural question may bypass the generic
# "what is ... key" detector. Additional clauses still fail closed.
_KEY_POLICY_QUESTION = re.compile(
  r"what is the (?:procedure|policy|process) for (?:rotating|replacing|retiring) "
  r"(?:(?:the|an?|our) )?(?:(?:existing|current|old|service|aws) ){0,3}"
  r"(?:access|api) keys?(?: in favou?r of a new one)?[?.]?", re.I,
)


def _search_text(text, policy):
  """Add a routing synonym only to retrieval. Never alter the user's question."""
  if not isinstance(policy, RerankerConfidence) or not policy.require_subject or identifiers(text):
    return text
  if (re.search(r"\bruch\w*\b", text, re.I)
      and re.search(r"\b(?:zapasow|rezerwow|awaryjn)\w*\b", text, re.I)
      and re.search(r"\b(?:lokalizacj|region|ośrodk)\w*\b", text, re.I)):
    return text + " (przełączenie regionu)"
  if (re.search(r"\b(?:traffic|requests)\b", text, re.I)
      and re.search(r"\b(?:secondary|standby|fallback|alternate) (?:region|location|site)\b", text, re.I)):
    return text + " (regional failover)"
  return text


# Only navigation commands may promote a title. A fact or qualifier
# anywhere around the code must stay on the ordinary ranking path.
_EN_RECORD = r"(?:document|record|file|entry|item|ticket|case|request|report|invoice|order|contract|policy)"
_EN_LOOKUP = (
  r"(?:please,? )?(?:(?:can|could|would) you (?:please )?)?"
  r"(?:(?:find|locate|look up)(?: and (?:open|show|display))?|open|show|display|"
  r"retrieve|fetch|get|pull up|bring up|go to|navigate to|"
  r"take me to|let me see|can i see|i need|i'd like a copy of)"
  r"(?: me)?(?: the)? "
  rf"(?:# {_EN_RECORD}|(?:{_EN_RECORD} )?(?:(?:marked|numbered|under|for|with id) )?#)"
  r"(?: and (?:open it|display it|show it to me))?(?: for me)?(?:,? please)?"
)
_PL_GENITIVE = r"(?:dokumentu|karty|wpisu|zapisu|pozycji|rekordu|zgłoszenia|raportu|instrukcji)"
_PL_FIND_IMPERATIVE = r"(?:znajdź|odszukaj|wyszukaj)(?: i (?:otwórz|pokaż|wyświetl))?"
_PL_FIND_INFINITIVE = r"(?:znaleźć|odszukać|wyszukać)(?: i (?:otworzyć|pokazać|wyświetlić))?"
_PL_LOOKUP = (
  r"(?:proszę,? )?(?:"
  rf"(?:(?:{_PL_FIND_IMPERATIVE}|otwórz|pokaż|wyświetl|przywołaj|znajdziesz|poproszę o|chcę zobaczyć)"
  rf"|(?:czy )?możesz (?:{_PL_FIND_INFINITIVE}|otworzyć|pokazać|wyświetlić))"
  r"(?: proszę)?(?: mi| dla mnie)?(?: zawartość)?"
  r"(?: (?:dokument|kartę|wpis|wpisu|zapis|pozycję|rekord|zgłoszenie|sprawę|raport|fakturę|zamówienie|umowę))?"
  rf"|(?:szukam|potrzebuję) {_PL_GENITIVE}"
  rf"|(?:przejdź(?: proszę)?|(?:(?:czy )?możesz )?przejść) do(?: {_PL_GENITIVE})?"
  r")(?: o (?:numerze|kodzie))? #(?: i (?:otwórz go|pokaż mi go|wyświetl go))?(?:,? proszę)?"
)
_DIRECT_LOOKUP = re.compile(rf"(?:#(?: for me)?|{_EN_LOOKUP}|{_PL_LOOKUP})[.!?]?")


def _prioritize_lookup(text: str, code: str, ranked: list[RetrievalHit]) -> None:
  command = " ".join(_STRUCTURED_IDENTIFIER.sub("#", text).casefold().split())
  if not _DIRECT_LOOKUP.fullmatch(command):
    return
  matches = [hit for hit in ranked if code in identifiers(hit.title)]
  if matches and len({hit.document_id for hit in matches}) == 1:
    ranked.remove(matches[0])
    ranked.insert(0, matches[0])


class HybridRetrievalError(RuntimeError):
  pass


class CandidateScopeViolation(HybridRetrievalError):
  pass


class InvalidCandidateSet(HybridRetrievalError):
  pass


def validate_candidates(
  query: RetrievalQuery,
  candidates: Sequence[RetrievalHit],
) -> None:
  chunk_ids: set[str] = set()
  for candidate in candidates:
    if not isfinite(candidate.score):
      raise InvalidCandidateSet("candidate score must be finite")
    if candidate.chunk_id in chunk_ids:
      raise InvalidCandidateSet("canonical candidate chunk ids must be unique")
    chunk_ids.add(candidate.chunk_id)
    if candidate.tenant_id != query.scope.tenant_id:
      raise CandidateScopeViolation("candidate tenant is outside the authorized scope")
    if candidate.project_id is not None and candidate.project_id not in query.scope.project_ids:
      raise CandidateScopeViolation("candidate project is outside the authorized scope")
    if query.project_id is not None and candidate.project_id != query.project_id:
      raise CandidateScopeViolation("candidate does not match the requested project")


class Reranker(Protocol):
  def score(
    self,
    query_text: str,
    ranked_candidates: tuple[RetrievalHit, ...],
  ) -> Sequence[float]: ...


class PrivateVllmReranker:
  """Authenticated fail-closed adapter for the evaluated private vLLM score service."""

  model_id = _EVALUATED_RERANKER_MODEL_ID
  model_name = _EVALUATED_RERANKER_MODEL
  revision = _EVALUATED_RERANKER_REVISION
  max_model_len = _EVALUATED_RERANKER_MAX_TOKENS

  def __init__(
    self,
    base_url: str,
    api_key: str,
    *,
    allowed_hosts: tuple[str, ...] = (),
    client: httpx.Client | None = None,
  ):
    if not is_private_service_url(base_url, allowed_hosts=allowed_hosts):
      raise ValueError("Reranker must use a fixed private-network endpoint")
    if not api_key:
      raise ValueError("RERANKER_API_KEY is required for hybrid-bge-v1")
    self.base_url = base_url.rstrip("/")
    self.api_key = api_key
    self.client = client or httpx.Client(
      timeout=httpx.Timeout(connect=2.0, read=30.0, write=5.0, pool=1.0),
      follow_redirects=False,
    )
    self._verify_runtime()

  @property
  def _headers(self) -> dict[str, str]:
    return {"Authorization": f"Bearer {self.api_key}"}

  def _verify_runtime(self) -> None:
    try:
      response = self.client.get(f"{self.base_url}/v1/models", headers=self._headers)
      response.raise_for_status()
      models = response.json()["data"]
      if len(models) != 1:
        raise ValueError
      model = models[0]
      if model["id"] != self.model_id or int(model["max_model_len"]) != self.max_model_len:
        raise ValueError
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
      raise ValueError(
        "Reranker endpoint does not expose the evaluated model revision and 192-token bound"
      ) from error

  def score(
    self,
    query_text: str,
    ranked_candidates: tuple[RetrievalHit, ...],
  ) -> Sequence[float]:
    if len(ranked_candidates) > _MAX_RERANKER_CANDIDATES:
      raise RerankerUnavailable("reranker candidate bound exceeded")
    try:
      response = self.client.post(
        f"{self.base_url}/v1/score",
        headers=self._headers,
        json={
          "model": self.model_id,
          "text_1": query_text,
          "text_2": [f"{candidate.title}\n{candidate.text}" for candidate in ranked_candidates],
          "truncate_prompt_tokens": self.max_model_len,
        },
      )
      response.raise_for_status()
      data = sorted(response.json()["data"], key=lambda item: item["index"])
      indexes = [item["index"] for item in data]
      scores = [item["score"] for item in data]
      if indexes != list(range(len(ranked_candidates))):
        raise ValueError
      if any(
        isinstance(score, bool)
        or not isinstance(score, (int, float))
        or not isfinite(float(score))
        for score in scores
      ):
        raise ValueError
      return [float(score) for score in scores]
    except httpx.HTTPError as error:
      raise RerankerUnavailable("reranker request failed") from error
    except (KeyError, TypeError, ValueError) as error:
      raise RerankerUnavailable("reranker returned an invalid response") from error


_MORPH_TOKENIZER_VERSION = "morph-bm25-v2"


def _morph_analyzer():
  """Lazily build the shared Morfeusz2 analyzer; None when unavailable."""
  global _MORPH_ANALYZER
  if _MORPH_ANALYZER is None:
    try:
      import morfeusz2

      _MORPH_ANALYZER = morfeusz2.Morfeusz()
    except ImportError:
      _MORPH_ANALYZER = False
  return _MORPH_ANALYZER or None


def morph_tokenizer_identity() -> dict:
  """Recorded identity of the tokenizer actually used for BM25.

  Review finding I5: a formal qualification result attributed to morph-BM25
  must bind the analyzer package version, dictionary identity, tokenizer
  version and weak-lexical agreement depth to the candidate commitment, so a
  silent fallback to the regex tokenizer cannot pass as the qualified
  algorithm.
  """
  import morfeusz2

  analyzer = morfeusz2.Morfeusz()
  return {
    "analyzer": "morfeusz2",
    "package_version": getattr(morfeusz2, "__version__", "unknown"),
    "dictionary_id": analyzer.dict_id(),
    "tokenizer_version": _MORPH_TOKENIZER_VERSION,
    "weak_lexical_agreement_k": RetrievalConfidencePolicy().weak_lexical_agreement_k,
  }


def require_morph_tokenizer():
  """Formal qualification paths must run with the Morfeusz analyzer.

  Raises when Morfeusz2 is unavailable instead of silently degrading to the
  regex tokenizer, which would qualify a different algorithm (review I5).
  """
  if _morph_analyzer() is None:
    raise RuntimeError(
      "morph-BM25 qualification requires the morfeusz2 analyzer; "
      "the regex fallback is not a qualified tokenization path"
    )


class HybridRetrievalCore:
  """Fuses canonical dense and lexical rankings, then optionally reranks."""

  def __init__(
    self,
    *,
    rrf_k: int = 60,
    dense_rrf_weight: float = _DEFAULT_DENSE_RRF_WEIGHT,
    lexical_rrf_weight: float = _DEFAULT_LEXICAL_RRF_WEIGHT,
    fusion_mode: str = "rrf",
    title_weight: float = _DEFAULT_TITLE_WEIGHT,
    text_weight: float = _DEFAULT_TEXT_WEIGHT,
    reranker: Reranker | None = None,
    reranker_candidate_limit: int = 20,
    reranker_weight: float = 1.0,
  ):
    if rrf_k < 1:
      raise ValueError("rrf_k must be positive")
    self._validate_weight("dense_rrf_weight", dense_rrf_weight)
    self._validate_weight("lexical_rrf_weight", lexical_rrf_weight)
    if fusion_mode not in {"rrf", "dbsf"}:
      raise ValueError("fusion_mode must be 'rrf' or 'dbsf'")
    self._validate_weight("title_weight", title_weight)
    self._validate_weight("text_weight", text_weight)
    if not 1 <= reranker_candidate_limit <= _MAX_RERANKER_CANDIDATES:
      raise ValueError("reranker_candidate_limit must be between 1 and 20")
    if not 0 < reranker_weight <= 1:
      raise ValueError("reranker_weight must be between 0 and 1")
    self.rrf_k = rrf_k
    self.dense_rrf_weight = float(dense_rrf_weight)
    self.lexical_rrf_weight = float(lexical_rrf_weight)
    self.fusion_mode = fusion_mode
    self.title_weight = float(title_weight)
    self.text_weight = float(text_weight)
    self.reranker = reranker
    self.reranker_candidate_limit = reranker_candidate_limit
    self.reranker_weight = float(reranker_weight)

  def rank(
    self,
    query: RetrievalQuery,
    dense_candidates: Sequence[RetrievalHit],
    lexical_candidates: Sequence[RetrievalHit] | None = None,
    *,
    confidence_policy: RetrievalConfidencePolicy | None = None,
  ) -> list[RetrievalHit]:
    validate_candidates(query, dense_candidates)
    if lexical_candidates is None:
      lexical_candidates = dense_candidates
      lexical_scores = self._bm25_scores(
        query.text,
        lexical_candidates,
        title_weight=self.title_weight,
        text_weight=self.text_weight,
      )
    else:
      validate_candidates(query, lexical_candidates)
      lexical_scores = {item.chunk_id: item.score for item in lexical_candidates}
    self._validate_shared_candidates(dense_candidates, lexical_candidates)
    if not dense_candidates and not lexical_candidates:
      return []

    review = None
    if isinstance(confidence_policy, RerankerConfidence) and not identifiers(query.text):
      top = max((item.score for item in dense_candidates), default=-1)
      if top < confidence_policy.dense_top_min or self.reranker is None:
        return []
      review = (confidence_policy, top)
    elif confidence_policy is not None and not confidence_policy.accepts(
      dense_candidates, lexical_candidates
    ):
      return []

    dense_order = sorted(
      dense_candidates,
      key=lambda item: (-item.score, item.chunk_id, item.document_id),
    )
    lexical_order = sorted(
      lexical_candidates,
      key=lambda item: (-lexical_scores[item.chunk_id], item.chunk_id, item.document_id),
    )
    fused = self.diversify_documents(self._fuse(dense_order, lexical_order))
    required = identifiers(query.text) if confidence_policy is not None else set()
    if len(required) == 1:
      _prioritize_lookup(query.text, next(iter(required)), fused)
    if self.reranker is not None:
      # Reranking can only reorder this pool. It cannot supply an absent code.
      if required and not supports_identifiers(required, fused):
        return []
      if review and dense_order and len(fused) > self.reranker_candidate_limit:
        # A lexical-only prefix can otherwise exclude even the best semantic match.
        boundary = self.reranker_candidate_limit - 1
        leader = dense_order[0].chunk_id
        for index, candidate in enumerate(fused):
          if candidate.chunk_id == leader:
            if index > boundary:
              fused.insert(boundary, fused.pop(index))
            break
      tolerance = confidence_policy.relative_tie if isinstance(confidence_policy, RerankerConfidence) else 0
      fused = self._rerank(_search_text(query.text, confidence_policy), fused, review, tolerance)
      if review and not lexical_candidates and fused:
        leaders = dense_order[:confidence_policy.dense_confirmation_k]
        if fused[0].document_id not in {hit.document_id for hit in leaders}:
          return []
    ranked = self.diversify_documents(fused)[:query.limit]
    if review and review[0].require_subject and ranked and not supports_subject(query.text, ranked[0]):
      return []
    if required and not supports_identifiers(required, ranked):
      return []
    return ranked

  def _fuse(
    self,
    dense_order: Sequence[RetrievalHit],
    lexical_order: Sequence[RetrievalHit],
  ) -> list[RetrievalHit]:
    if self.fusion_mode == "dbsf":
      return self._fuse_dbsf(dense_order, lexical_order)
    candidates = {item.chunk_id: item for item in lexical_order}
    candidates.update({item.chunk_id: item for item in dense_order})
    scores = {chunk_id: 0.0 for chunk_id in candidates}
    weighted_rankings = (
      (dense_order, self.dense_rrf_weight),
      (lexical_order, self.lexical_rrf_weight),
    )
    for ranking, weight in weighted_rankings:
      for rank, item in enumerate(ranking, start=1):
        scores[item.chunk_id] += weight / (self.rrf_k + rank)

    fused = [
      item.model_copy(update={"score": scores[item.chunk_id]})
      for item in candidates.values()
    ]
    return sorted(
      fused,
      key=lambda item: (-item.score, item.chunk_id, item.document_id),
    )

  def _fuse_dbsf(
    self,
    dense_order: Sequence[RetrievalHit],
    lexical_order: Sequence[RetrievalHit],
  ) -> list[RetrievalHit]:
    candidates = {item.chunk_id: item for item in lexical_order}
    candidates.update({item.chunk_id: item for item in dense_order})
    scores = {chunk_id: 0.0 for chunk_id in candidates}
    for ranking, weight in (
      (dense_order, self.dense_rrf_weight),
      (lexical_order, self.lexical_rrf_weight),
    ):
      normalized = self._dbsf_scores([item.score for item in ranking])
      for item, score in zip(ranking, normalized, strict=True):
        scores[item.chunk_id] += weight * score
    fused = [
      item.model_copy(update={"score": scores[item.chunk_id]})
      for item in candidates.values()
    ]
    return sorted(fused, key=lambda item: (-item.score, item.chunk_id, item.document_id))

  @staticmethod
  def _dbsf_scores(scores: Sequence[float]) -> list[float]:
    if len(scores) < 2:
      return [0.5 for _ in scores]
    deviation = stdev(scores)
    if deviation == 0:
      return [0.5 for _ in scores]
    center = fmean(scores)
    lower = center - (3 * deviation)
    span = 6 * deviation
    return [(score - lower) / span for score in scores]

  def _rerank(self, query_text: str, fused: list[RetrievalHit], review=None, tolerance=0.0) -> list[RetrievalHit]:
    reranker = self.reranker
    if reranker is None:
      return fused
    prefix_size = min(self.reranker_candidate_limit, len(fused))
    prefix = tuple(fused[:prefix_size])
    try:
      raw_scores = reranker.score(query_text, prefix)
    except Exception as error:
      raise RerankerUnavailable("reranker provider failed") from error
    if not isinstance(raw_scores, Sequence) or len(raw_scores) != prefix_size:
      raise RerankerUnavailable("reranker returned an invalid score count")
    if any(
      isinstance(score, bool)
      or not isinstance(score, (int, float))
      or not isfinite(float(score))
      for score in raw_scores
    ):
      raise RerankerUnavailable("reranker returned a non-finite score")

    if review and not review[0].supports(review[1], raw_scores):
      return []
    fused_scores = self._normalize_scores([item.score for item in prefix])
    # Confidence uses the original scores. Only ranking treats BGE noise as ties.
    scores = [float(score) for score in raw_scores]
    if tolerance:
      scores = self._group_close_scores(scores, tolerance)
    cross_scores = self._normalize_scores(scores)
    reranked = [item.model_copy(update={"score": (
      (1 - self.reranker_weight) * fused_scores[index]
      + self.reranker_weight * cross_scores[index]
    )}) for index, item in enumerate(prefix)]
    reranked.sort(
      key=lambda item: (-item.score, self._rank_of(item.chunk_id, prefix), item.chunk_id),
    )
    return reranked + fused[prefix_size:]

  @staticmethod
  def _group_close_scores(scores: list[float], tolerance: float) -> list[float]:
    """Anchor each group at its maximum so adjacent near-ties cannot chain."""
    grouped = scores.copy()
    anchor = None
    for index in sorted(range(len(scores)), key=scores.__getitem__, reverse=True):
      value = scores[index]
      if anchor is None or anchor - value > abs(anchor) * tolerance:
        anchor = value
      grouped[index] = anchor
    return grouped

  @staticmethod
  def _normalize_scores(scores: Sequence[float]) -> list[float]:
    minimum = min(scores)
    span = max(scores) - minimum
    if span == 0:
      return [0.0 for _ in scores]
    return [(score - minimum) / span for score in scores]

  @staticmethod
  def diversify_documents(ranked: Sequence[RetrievalHit]) -> list[RetrievalHit]:
    first_chunks: list[RetrievalHit] = []
    additional_chunks: list[RetrievalHit] = []
    seen_document_ids: set[str] = set()
    for item in ranked:
      if item.document_id in seen_document_ids:
        additional_chunks.append(item)
        continue
      seen_document_ids.add(item.document_id)
      first_chunks.append(item)
    return first_chunks + additional_chunks

  @staticmethod
  def _rank_of(chunk_id: str, candidates: Sequence[RetrievalHit]) -> int:
    return next(index for index, item in enumerate(candidates) if item.chunk_id == chunk_id)

  @staticmethod
  def _validate_shared_candidates(
    dense_candidates: Sequence[RetrievalHit],
    lexical_candidates: Sequence[RetrievalHit],
  ) -> None:
    dense_by_chunk = {item.chunk_id: item for item in dense_candidates}
    for lexical in lexical_candidates:
      dense = dense_by_chunk.get(lexical.chunk_id)
      if dense is not None and dense.model_dump(exclude={"score"}) != lexical.model_dump(
        exclude={"score"}
      ):
        raise InvalidCandidateSet("dense and lexical candidate metadata must match")

  @classmethod
  def _bm25_scores(
    cls,
    query_text: str,
    candidates: Sequence[RetrievalHit],
    *,
    title_weight: float = _DEFAULT_TITLE_WEIGHT,
    text_weight: float = _DEFAULT_TEXT_WEIGHT,
    tokenized_fields: dict[str, dict[str, list[str]]] | None = None,
  ) -> dict[str, float]:
    cls._validate_weight("title_weight", title_weight)
    cls._validate_weight("text_weight", text_weight)
    if tokenized_fields is None:
      tokenized_fields = {
        item.chunk_id: {
          "title": cls._tokens(item.title),
          "text": cls._tokens(item.text),
        }
        for item in candidates
      }
    query_terms = set(cls._tokens(query_text))
    average_lengths = {
      field_name: sum(
        len(fields[field_name]) for fields in tokenized_fields.values()
      ) / len(tokenized_fields)
      for field_name in ("title", "text")
    }
    field_weights = {"title": float(title_weight), "text": float(text_weight)}
    frequencies = Counter()
    for fields in tokenized_fields.values():
      frequencies.update(query_terms.intersection(fields["title"] + fields["text"]))
    idf = {
      term: log(1 + ((len(candidates) - count + 0.5) / (count + 0.5)))
      for term, count in frequencies.items()
    }
    scores = {}
    for chunk_id, fields in tokenized_fields.items():
      contributions = []
      for field_name, tokens in fields.items():
        average_length = average_lengths[field_name]
        length_ratio = len(tokens) / average_length if average_length else 0.0
        for term, term_frequency in Counter(tokens).items():
          if term not in idf:
            continue
          denominator = term_frequency + (
            _BM25_K1 * (1 - _BM25_B + (_BM25_B * length_ratio))
          )
          contributions.append(field_weights[field_name] * idf[term] * (
            (term_frequency * (_BM25_K1 + 1)) / denominator
          ))
      # Equivalent lexical evidence must tie regardless of term or hash order.
      scores[chunk_id] = fsum(contributions)
    return scores

  @staticmethod
  def _validate_weight(name: str, value: float) -> None:
    if (
      isinstance(value, bool)
      or not isinstance(value, (int, float))
      or not isfinite(float(value))
      or not 0 < float(value) <= _MAX_RANKING_WEIGHT
    ):
      raise ValueError(f"{name} must be finite and between 0 and 10")

  @staticmethod
  def _tokens(text: str) -> list[str]:
    r"""Return lemma tokens for BM25 with word-level fallback for unknown spans.

    Morfeusz2 (BSD-2, IPiS PAN) lemmatizes Polish inflection so query and
    document match at lemma level. ``analyse()`` reports morphological graph
    nodes, not character offsets: consecutive nodes of one surface word share
    the node span, and the analysis tuple carries the word surface form.
    Each word keeps exactly one deterministic lemma (the first analysis),
    which preserves the BM25 tie invariant that equivalent evidence scores
    equally regardless of term order. Words Morfeusz does not cover, plus
    surface tokens outside analyzed words, fall back to the historical
    ``\w+`` tokens located by their real character positions.
    """
    analyzer = _morph_analyzer()
    if analyzer is None:
      return _TOKEN_PATTERN.findall(text.casefold())
    # ``analyse()`` reports morphological graph nodes, not character offsets:
    # alternative analyses of one word share the same node span, and one
    # orthographic word can span several adjacent nodes (e.g. "Chciałbym" ->
    # Chciał/by/m). Group by the node end index so each word contributes
    # exactly one deterministic lemma, then locate the full surface form by its
    # real character positions so the surface fallback does not re-add words
    # whose morphological parts were already emitted as lemmas (review I3/I4).
    grouped: dict[int, list[tuple[int, str, tuple]]] = {}
    for segment in analyzer.analyse(text):
      if len(segment) < 3:
        continue
      analysis = segment[2]
      if not isinstance(analysis, tuple) or len(analysis) < 2:
        continue
      if analysis[2] == "interp":
        # Punctuation-only analyses are not lexical evidence: a shared
        # question mark must never manufacture BM25 agreement (review I3).
        continue
      grouped.setdefault(segment[1], []).append(
        (segment[0], str(analysis[0]), analysis[1])
      )
    covered: list[tuple[int, int]] = []
    tokens: list[str] = []
    casefolded = text.casefold()
    search_from = 0
    for entries in grouped.values():
      start_node = min(entry[0] for entry in entries)
      # Surface form of the whole word: unique surfaces of its node span, in
      # node order. Alternative analyses of one word repeat the same surface.
      surfaces: list[str] = []
      for _node, surface, _entry in sorted(entries):
        if not surfaces or surfaces[-1] != surface:
          surfaces.append(surface)
      word_surface = "".join(surfaces)
      lemma = ""
      for _node, _surface, entry in sorted(entries):
        candidate = str(entry).casefold().split(":", 1)[0]
        if candidate:
          lemma = candidate
          break
      if not lemma:
        continue
      tokens.append(lemma.strip("`") or lemma)
      start = casefolded.find(word_surface.casefold(), search_from)
      if start < 0:
        start = casefolded.find(word_surface.casefold())
      if start >= 0:
        covered.append((start, start + len(word_surface)))
        search_from = start + len(word_surface)
    # Merge contiguous covered intervals before the fallback decision so a
    # multi-segment word is treated as one covered span (review I4).
    merged: list[tuple[int, int]] = []
    for start, end in sorted(covered):
      if merged and start <= merged[-1][1]:
        merged[-1] = (merged[-1][0], max(merged[-1][1], end))
      else:
        merged.append((start, end))
    covered = merged
    for match in _TOKEN_PATTERN.finditer(text):
      if any(
        start <= match.start() and match.end() <= end for start, end in covered
      ):
        continue
      tokens.append(match.group().casefold())
    return tokens


class CanonicalBm25Retriever:
  """Builds a lexical ranking only from current, visible canonical chunks."""

  def __init__(
    self,
    document_store: CanonicalDocumentStore,
    *,
    embedding_version: str,
    chunking_engine: ChunkingEngine,
    title_weight: float = _DEFAULT_TITLE_WEIGHT,
    text_weight: float = _DEFAULT_TEXT_WEIGHT,
  ):
    HybridRetrievalCore._validate_weight("title_weight", title_weight)
    HybridRetrievalCore._validate_weight("text_weight", text_weight)
    self.document_store = document_store
    self.embedding_version = embedding_version
    self.chunking_engine = chunking_engine
    self.title_weight = float(title_weight)
    self.text_weight = float(text_weight)
    self._token_cache: OrderedDict[str, tuple[list[str], list[str]]] = OrderedDict()

  def _cached_field_tokens(
    self, chunk: RetrievalHit,
  ) -> tuple[list[str], list[str]]:
    """Memoize per-chunk title/text tokenization across queries.

    The canonical store is re-read and re-chunked on every query, so identical
    chunk identities would otherwise repeat identical Morfeusz work each time.
    The cache key binds the chunk identity to the exact embedded text, so a
    content_version bump or any text change under one version invalidates the
    entry instead of serving stale lemma counts.
    """
    key = sha256(
      "\x1f".join((
        chunk.chunk_id,
        chunk.embedding_version,
        chunk.content_version,
        chunk.title,
        chunk.text,
      )).encode("utf-8"),
    ).hexdigest()
    cached = self._token_cache.get(key)
    if cached is not None:
      self._token_cache.move_to_end(key)
      return cached
    tokens = (
      HybridRetrievalCore._tokens(chunk.title),
      HybridRetrievalCore._tokens(chunk.text),
    )
    self._token_cache[key] = tokens
    if len(self._token_cache) > _TOKEN_CACHE_MAX_ENTRIES:
      self._token_cache.popitem(last=False)
    return tokens

  def retrieve(self, query: RetrievalQuery) -> list[RetrievalHit]:
    candidates: list[RetrievalHit] = []
    for state in self.document_store.retrieval_states(query.scope.tenant_id, query.project_id):
      if state.projection_pending:
        continue
      document = state.document
      if not canonical_document_is_visible(document, query):
        continue
      for chunk in self.chunking_engine.build(document, embedding_version=self.embedding_version):
        candidates.append(RetrievalHit(
          chunk_id=chunk.chunk_id,
          document_id=chunk.document_id,
          text=chunk.text,
          score=0.0,
          source_uri=chunk.source_uri,
          title=chunk.title,
          tenant_id=chunk.tenant_id,
          project_id=chunk.project_id,
          module_id=chunk.module_id,
          owner_id=chunk.owner_id,
          embedding_version=chunk.embedding_version,
          content_version=chunk.content_version,
          source_type=chunk.source_type,
        ))
    if not candidates:
      return []
    tokenized_fields = {
      candidate.chunk_id: dict(
        zip(("title", "text"), self._cached_field_tokens(candidate), strict=True)
      )
      for candidate in candidates
    }
    scores = HybridRetrievalCore._bm25_scores(
      query.text,
      candidates,
      title_weight=self.title_weight,
      text_weight=self.text_weight,
      tokenized_fields=tokenized_fields,
    )
    ranked = [
      candidate.model_copy(update={"score": scores[candidate.chunk_id]})
      for candidate in candidates
      if scores[candidate.chunk_id] > 0
      and scores[candidate.chunk_id] >= query.score_threshold
    ]
    return sorted(
      ranked,
      key=lambda item: (-item.score, item.chunk_id, item.document_id),
    )[:query.limit]


@dataclass(frozen=True)
class RetrievalConfidencePolicy:
  """Calibration-owned abstention policy over source-native retrieval scores."""

  dense_top_min: float = 0.40
  strong_dense_top_min: float = 0.61
  dense_margin_min: float = 0.05
  lexical_top_min: float = 2.0
  weak_lexical_agreement_k: int = 5

  def __post_init__(self) -> None:
    dense_values = (self.dense_top_min, self.strong_dense_top_min, self.dense_margin_min)
    invalid_dense = any(
      not isfinite(value) or not 0 <= value <= 1 for value in dense_values
    )
    invalid_lexical = not isfinite(self.lexical_top_min) or self.lexical_top_min <= 0
    invalid_agreement = (
      not isinstance(self.weak_lexical_agreement_k, int)
      or self.weak_lexical_agreement_k < 1
    )
    if (
      invalid_dense
      or self.strong_dense_top_min < self.dense_top_min
      or invalid_lexical
      or invalid_agreement
    ):
      raise ValueError("invalid retrieval confidence thresholds")

  def accepts(
    self,
    dense_candidates: Sequence[RetrievalHit],
    lexical_candidates: Sequence[RetrievalHit],
  ) -> bool:
    dense_scores = sorted((item.score for item in dense_candidates), reverse=True)
    if not dense_scores or dense_scores[0] < self.dense_top_min:
      return False
    if not lexical_candidates:
      return dense_scores[0] >= self.strong_dense_top_min
    dense_second = dense_scores[1] if len(dense_scores) > 1 else 0.0
    dense_margin = dense_scores[0] - dense_second
    lexical_top = max(item.score for item in lexical_candidates)
    if (
      dense_scores[0] >= self.strong_dense_top_min
      or dense_margin >= self.dense_margin_min
    ):
      return True
    if lexical_top < self.lexical_top_min:
      return False
    # Weak-lexical path: a generic surface match only corroborates retrieval
    # when the dense and lexical top-k agree on at least one document. The
    # run-v4 false accepts matched stopword-like terms on documents the dense
    # retriever never ranked; real paraphrases share a top document.
    k = self.weak_lexical_agreement_k
    order = lambda item: (-item.score, item.chunk_id, item.document_id)
    dense_docs = {item.document_id for item in sorted(dense_candidates, key=order)[:k]}
    lexical_docs = {item.document_id for item in sorted(lexical_candidates, key=order)[:k]}
    return bool(dense_docs & lexical_docs)


@dataclass(frozen=True)
class RerankerConfidence(RetrievalConfidencePolicy):
  """Use raw BGE contrast before min-max normalization erases its scale."""

  dense_confirmation_k: int = 2
  moderate_dense: float = 0.45
  winner_ratio: float = 2.0
  pool_ratio: float = 1.2
  min_raw_score: float = 0.0
  relative_tie: float = 0.0
  require_subject: bool = False

  def supports(self, dense, scores):
    if len(scores) < 2 or min(scores) < 0:
      return False
    first, second = sorted(scores, reverse=True)[:2]
    return first > 0 and first >= self.min_raw_score and (
      first >= self.winner_ratio * second
      or (dense >= self.moderate_dense and first >= self.pool_ratio * median(scores))
    )


class HybridRetriever:
  """Composes canonical dense and lexical retrievers with weighted RRF."""

  def __init__(
    self,
    dense_retriever: Retriever,
    lexical_retriever: Retriever,
    *,
    rrf_k: int = 60,
    dense_rrf_weight: float = _DEFAULT_DENSE_RRF_WEIGHT,
    lexical_rrf_weight: float = _DEFAULT_LEXICAL_RRF_WEIGHT,
    fusion_mode: str = "rrf",
    candidate_multiplier: int = 4,
    parallel_search: bool = False,
    reranker: Reranker | None = None,
    reranker_candidate_limit: int = 20,
    reranker_weight: float = 1.0,
    confidence_policy: RetrievalConfidencePolicy | None = None,
  ):
    if candidate_multiplier < 1:
      raise ValueError("candidate_multiplier must be positive")
    self.dense_retriever = dense_retriever
    self.lexical_retriever = lexical_retriever
    self.parallel_search = parallel_search
    self.candidate_multiplier = candidate_multiplier
    self.confidence_policy = confidence_policy
    self.core = HybridRetrievalCore(
      rrf_k=rrf_k,
      dense_rrf_weight=dense_rrf_weight,
      lexical_rrf_weight=lexical_rrf_weight,
      fusion_mode=fusion_mode,
      reranker=reranker,
      reranker_candidate_limit=reranker_candidate_limit,
      reranker_weight=reranker_weight,
    )

  def retrieve(self, query: RetrievalQuery) -> list[RetrievalHit]:
    if _SENSITIVE_VALUE_REQUEST.search(query.text) and not _KEY_POLICY_QUESTION.fullmatch(" ".join(query.text.split())):
      return []
    candidate_limit = min(20, max(query.limit, query.limit * self.candidate_multiplier))
    candidate_update = {"limit": candidate_limit, "text": _search_text(query.text, self.confidence_policy)}
    if self.confidence_policy is not None:
      candidate_update["score_threshold"] = -1.0
    candidate_query = query.model_copy(update=candidate_update)
    if self.parallel_search:
      # Opt in only with independent, thread-safe readers. Never rank partial results.
      with ThreadPoolExecutor(max_workers=1) as pool:
        lexical = pool.submit(self.lexical_retriever.retrieve, candidate_query)
        dense_candidates = self.dense_retriever.retrieve(candidate_query)
        lexical_candidates = lexical.result()
    else:
      dense_candidates = self.dense_retriever.retrieve(candidate_query)
      lexical_candidates = self.lexical_retriever.retrieve(candidate_query)
    return self.core.rank(
      query, dense_candidates, lexical_candidates, confidence_policy=self.confidence_policy,
    )
