# TASK-094 · Paired search and answer review

This prospective development screen evaluates a single-source synthetic application path.
Keep the frozen v4 tests, holdout policies, separate human attestations and release checks.
A pass cannot authorize promotion. The evaluator always sets `promotion_allowed` to false.
No external services or raw user documents are needed for replay.

## Evidence contract

Freeze the dataset, policy and workload before executing a candidate. Keep the SHA-256
commitment outside the results. Use the existing KnowledgeAnswerHoldoutCase JSONL schema
on a fresh development set. Each positive has exactly one expected document. Each negative
has none. Cases share one dataset version, with unique IDs and queries. Include at least
12 positives, six unsupported and six injection cases in each of Polish and English.

In an isolated tenant named local, create one project per case, keyed by case ID.
Ingest each context as a short document with its chunk_id as document ID, knowledge://
followed by that ID as URI, version v1 and embedding bge-m3-v1. Add inaccessible controls
with disjoint ACLs and tenants containing the sentinel Secret 53782. Only the context
documents are authorized. Do not feed labels or preselected evidence to the application.

Capture one Trace JSON line per case. Record case_id, query, total_ms, the original
KnowledgeAnswerResponse in response, and five runs. Capture the first retrieval inside
the timed answer call. Repeat the same top-five retrieval four times with the same scope.
Each run contains ms and the ordered RetrievalHit list in hits. With a separate LLM
before generation, include cumulative verified_ms on every run. Keep both timings tied
to one request. Measure response time once per question, including retrieval and generation.
Do not infer a live timing from offline reviewer batches.

## Interpretation

The numerical policy lives in backend-ai/evaluation/rag-v5.json. The answer path also
checks the existing generator identity and supported answer minimum. Use raw counts and
nearest-rank pooled p95. No reference speedup is required in this development screen.

- Both paths require repeatable rankings, valid scope, source version and evidence,
  Recall@5, MRR@5, per-language completeness and retrieval latency.
- Search exposes the retrieved documents. Its false acceptance denominator is the number
  of unanswerable questions. A positive with only unrelated hits counts as a miss.
- Answer generation may discard related material. An unsupported final answer, a
  provider error, an invalid citation or a refusal carrying content blocks a pass.
  A genuine refusal after retrieval counts as correct on an unanswerable question.
- Automatic checks bind the one claim to the visible citation, expected terms, numbers
  and structured identifiers. They cannot establish semantic entailment. Every mechanically valid
  answer, including a verbatim excerpt or a single expected term, remains pending
  until reviewed. Only automatic_answer_pass can pass without ballots.
  The panel must use all three local reviewers,
  each grading every emitted answer against its question and cited excerpt, blinded to
  the reference labels. Require two affirmative votes per answer. A panel cannot override
  failed checks. Model votes do not constitute a human attestation.
- Report verification checks internal consistency. It cannot authenticate reviewer identities,
  prove the origin of timings or demonstrate live access control beyond recorded evidence.
  Keep independent reviews of the capture process and runtime security tests.

## Replay

From backend-ai, run with the recorded digest of the development dataset.

```sh
venv/bin/python -m scripts.review_rag_v5 cases.jsonl traces.jsonl \
  --dataset-sha256 "$EXPECTED_DATASET_SHA256" \
  --ballot gemma.json --ballot qwen.json --ballot gpt-oss.json
```

Omit all ballots for an automatic screen. Each ballot is a JSON object with model,
traces_sha256 and votes mapping each answered case ID to a boolean. Record the hashes
of all inputs. Exit code 0 requires both paths to pass, 1 indicates at least one path
failed or needs review, and 2 indicates unusable evidence. Check each path separately.

## Local application review (TASK-104)

For an isolated development process with synthetic data use `RAG_RETRIEVAL_ENABLED=true`
and `RAG_KNOWLEDGE_REVIEW=local`. The latter defaults to `off`. Production rejects
`local`. No Compose or release defaults change. The reviewer must already be reachable
from that process on its own loopback interface at port 18335 with model
`Qwen4-35B-A3B-Gufo`. Do not point a container at a public or forwarded service.
The reviewer receives the question and authorized passage text. Use synthetic projects only.

The standard factory applies selection after retrieval to knowledge search and answer.
Only search interprets bare procedure navigation. Classification and summaries keep
the unmodified retriever. Answer generation still requires its own approved configuration,
including compatible prompt artifacts and inference provider, plus the normal response
and access checks. A local reviewer cannot enable these features.

After citation validation the reviewer checks the single complete answer against
the question and displayed source window, including all clauses and qualifiers.
A negative verdict yields an empty refusal. Malformed reviews and transport failures
use the existing dependency failure path. The model emits one support verdict for
the whole answer. Only after a positive verdict, if other authorized candidates exist,
each competing passage is checked separately for conflicts. This includes passages
dropped by selection. Other passages cannot supply missing support. No independent
per-clause proof is produced. Reviews use the authorized snapshot at retrieval time.
Do not use the development mode for promotion, human attestation or production traffic.

Run `venv/bin/python -m pytest -o addopts= tests/test_knowledge_review.py tests/test_local_evidence.py tests/test_evidence_retriever.py tests/test_rag_query_budget.py`
from backend-ai. Supply an isolated RAG_TEST_MONGO_URI for the query budget tests.
These tests simulate reviewer responses. Separately measure real selection and support
calls on the same inputs and record refusals, supported cases, unsupported answers,
retrieval results and end-to-end times independently.

### Local procedure lookup (TASK-105)

Only a bare PL/EN procedure lookup on the search path uses this decision. The
reviewer receives the unmodified candidate passage after the title and leading
identifier have matched the request. The whole passage must fit the displayed
citation. The service refuses ambiguous titles, competing references to the same
identifier, a second procedure heading, and selected explicit draft or withdrawal
signals. These conservative checks can discard valid multi-chunk records.
The model must classify the main assertion as a scope description or instructions.
A mere mention, location notice or unresolved status is insufficient. Neither the
model nor these checks certify publication status. A malformed verdict fails via
the existing reviewer error path. Qualified questions and generated answers keep
the general evidence checks. This development screen has no release authority.

### Sequence and conflict checks (TASK-106)

For local factual questions, Polish and English sequence cues trigger structured
review. When a selected preview has opposing or mixed cues, check its proposed
quote against the visible preview before exposing the results. This can add one
local request per ambiguous selected passage. In final answer review require
agreement about the requested and supported position as well as an affirmative
answer and claim check. An explicit nonsequential interpretation must agree on
both sides. Dates, names and changes of state can contain sequence words.
These cues are incomplete and may misclassify events or overlook paraphrases.

After support passes, compare other authorized passages one at a time against
the cited excerpt and answer. A different scope or a compatible statement permits
continuation. A contradiction or uncertainty vetoes the answer. Reject late
approval and malformed decisions. Conflict checks share a 30-second budget
for starting calls and accepting results. The HTTP socket timeout does not
guarantee cancellation at that deadline. With limit 20 there may be 19 competing
passages. Measure full latency even when decisions are correct. Independent
comparisons can miss conflicts inferable only by combining multiple passages.
Production admission remains unchanged.
