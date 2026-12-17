# TASK-050 — confidence-gated retrieval without a separate reranker

## Decision

Retain `hybrid-bge-v1` and its private pinned reranker. TASK-050 fixed the evaluation defect that applied one
threshold to incomparable dense cosine and BM25 score scales, added a post-fusion confidence candidate and
required structured identifiers to be present in canonical evidence. The candidate materially improved the
tuning split, but the independently seeded qualification packet failed the frozen answerability and latency
gates. The original TASK-049 validation seed remained sealed and no runtime pointer, Compose default,
deployment or production state changed.

This is not a security-gate failure. Forbidden, stale, cross-scope and duplicate hit rates remained zero. The
failure is quality: eight Polish semantic paraphrases and one English paraphrase were missed, while three
unstructured English no-answer questions still received unrelated evidence. Tuning further on the observed
qualification packet would invalidate it, so the attempt stops here.

## TASK-090 — full analysis evaluation

The worker's full golden evaluation retrieves once per case. The service uses
the requested project, the evaluation limit and its configured score threshold.
The report and the generation request share those hits. The full timer includes
generation. Use the separate retrieval runner for the retrieval p95 budget.

For an annotated full-analysis case, list alternative supporting phrases in
`allowed_evidence` and the approved chunks in `allowed_citation_ids`.
Groundedness requires a phrase in the visible excerpt of an approved,
non-forbidden citation. Matching normalizes Unicode, whitespace and case and
checks word boundaries. This is a literal excerpt check and cannot establish
semantic entailment. Citation correctness still measures chunk IDs separately.
Unannotated cases retain their historical citation-presence metric.
Retrieval-only evaluation does not generate citations.

## TASK-092 — standalone dense retrieval

For dense-v1, a structured code in the request must appear as a whole token
in the returned canonical title or text. Filter unrelated vectors before the
MongoDB read. Recheck every requested code across the authorized result window
after validation. A missing, stale or inaccessible match cannot satisfy the
request. The existing top-k and candidate caps still apply. This check also
covers hyphenated product names containing digits. It does not establish that
a matching document answers the question.

Hybrid retrieval still gathers raw dense candidates for fusion. Historical
calibration uses the raw retriever. To reproduce standalone application
behavior in development, construct CanonicalRetriever with require_identifiers=True.
No threshold, model selection or production promotion changes.

## TASK-089 — prospective retrieval policy v4

Require at least 98% correct return or abstain decisions on unique cases.
Reject any result on an unanswerable question. For each of Polish and English,
at least 95% of answerable questions must retrieve every relevant document.
Use counts before rounding. For example, 15/16 fails even if the global
decision score is 95/96. Keep Recall@5 ≥ 0.90, MRR@5 ≥ 0.80, language floors,
non-inferiority and zero safety violations. Development screening also requires
at least 20 adjacent negatives per language. Keep the existing sealed policies.

Warm retrieval p95 must be at most 125 ms and, in paired comparisons,
at most 0.60 times reference retrieval p95. For an additional LLM check,
record `semantic_verifier` as `{"kind":"llm","model":"actual-model-id"}`
in each development configuration. Each run must include a
`retrieval_latencies_ms` object mapping every case ID to its measured
retrieval time. Case `latency_ms` includes the verifier and has a separate
pooled p95 limit of 250 ms. Keep both timings from the same request.
Report the ratio of retrieval stages as `p95_ratio`. Require stable decisions
across five runs and verify user-visible latency before release. The fixed
TASK-050 candidate has no LLM stage and uses the 125 ms limit.

## TASK-084 — paired development measurements

From backend-ai run
`venv/bin/python -m scripts.review_retrieval DIRECTORY CHALLENGER --incumbent REFERENCE`.
Use the same development cases.jsonl and report.json as in TASK-077. Each
name identifies five runs suffixed -0 through -4 in reports and configurations.
Alternate the order on a warm, isolated host. Keep each configuration fixed.
Record the actual provider, revision, precision and hardware with the experiment.

The command verifies all ten rankings and their metrics against the same case
digest. It requires stable results per series and pools every raw case latency
before computing each p95. It checks the bilingual development screen together
with the v4 limits above and the inherited TASK-049 non-inferiority limits.
Exit 1 reports failed checks. Exit 2 reports invalid evidence. A successful
comparison is development evidence only. The command cannot establish that
a named reference is the serving model, verify hardware or certify warm-up.
Keep independent qualification and sealed validation separate.

## TASK-082 — knowledge answers with one citation

The PL and EN knowledge-answer 1.0.0 prompts require one passage to support
the whole answer. For a question containing structured codes, the provider
keeps only passages whose text contains every requested code as a whole
token, ignoring case. The title is not rendered. A code in a title alone,
a longer token sharing the same prefix or codes split across passages cannot
satisfy this contract. The rule also treats hyphenated product names with
digits as codes. Ordinary retrieval and the classification prompt are unchanged.

If no eligible passage survives the token budget, skip inference for that
stage and return insufficient context. A local refusal before any model call
records zero input tokens and cannot reset provider failures. Search can
still retrieve several sources for a comparison that this answer contract
cannot express. Matching codes does not prove that the requested facts exist.

## TASK-081, TASK-085 and TASK-086 — direct document lookups

A lexical hit can rank below the returned window even when its title contains
the exact requested code. After source validation and confidence checks, move
the highest ranked chunk with that title to the front of the fused pool for a
bare code or a recognized Polish or English navigation command. Require one
matching document among the bounded candidates. This does not imply global
uniqueness. Keep supporting hits, the configured reranker and final identifier
checks. If reranking drops the code, abstain as before.

The entire normalized request must match a navigation phrase. Recognized
forms include polite prefixes and suffixes, document types, and explicit
ID markers such as "with ID" or "o numerze". Destination requests and
combined find-and-open commands can refer to the same record. Additional
actions such as signing or deleting do not qualify. These forms express lookup intent
only. A document type in the request does not verify the type of the hit.
Other requests, including questions about a fact in the record and comparisons,
keep normal fusion. A title alone does not establish that the answer is present.
This change does not qualify or promote a model.

## TASK-080 — avoid unnecessary reranker calls

In the confidence-gated path, validate both candidate sets and shared
chunk consistency first. Check source confidence before fusion. If a
reranker is configured, check the full fused pool for missing codes before
sending anything to the reranker. It can only reorder existing evidence.
Keep the final check because a requested code can drop below the limit.
For an already unsupported query this means a normal abstention even if
the reranker is down. Errors on eligible calls still follow the existing
unavailable-provider path. No new configuration is needed.

## TASK-079 — complete identifiers in returned evidence

The confidence-gated hybrid application path and the TASK-050 candidate now
require each distinct structured code in the query to occur as a whole token
in a returned canonical title or passage, ignoring case. The check runs after
scope validation, ranking, document diversification and truncation. For
example, `PL-123-X` cannot satisfy a request for `PL-123`. If a required code
drops below the requested limit, abstain. A supporting document without a
code may still accompany the requested records.

This necessary condition does not establish that the passages answer every
question about the records. It also treats alphanumeric hyphenated product
names containing digits as codes. Dense-only retrieval and historical
candidates without a confidence policy are unchanged. Replaying a historical
packet on this branch exercises the current code. Use the original recorded
commit to reproduce the previous substring behavior. No candidate promotion
or new runtime configuration follows from this correction.

## TASK-078 — replay and fresh evidence

Changing the seed left 24 of 104 questions unchanged across development and
v2 qualification (16 paraphrases and 8 unstructured negatives). The other 80
use templates with seeded identifiers. Treat the results below as historical
diagnostics. For a historical run, pass `--replay` to
`scripts/run_task050_qualification.py` with the original v2 policy and seed.
The resulting scope is `historical_replay_only`.

For a new attempt, freeze the candidate commit and a private policy before scoring.
Apply `app.rag.retrieval_policy.current_policy` to the parsed JSON from
`evaluation/retrieval-task050-v1/policy-v2.json` to create v4. Fresh runs
require schema `task050-policy-v4`; a freshly constructed v3 policy is
rejected. A v3 policy is only accepted under `--replay` together with an
independently registered historical commitment passed via
`--replay-v3-commitment`. In the new v4 copy replace
`qualification_seed_sha256` with the SHA-256 of a new private seed, and add
`questions_sha256` for the exact bytes of a private UTF-8 JSON array. Supply
that file via `--questions FILE` alongside `--policy POLICY --seed-file SEED
--output RESULT`. Each object contains only `case_id` and `task`, once for
each of the 24 cases. Preserve language, intended facts and answerability.
Check against earlier private packets and verify labels separately before
freezing. The runner checks commitments, reserved seeds, fixed gates,
identifiers and normalized duplicates against the generated base and within
the replacements. It cannot establish semantic novelty, attest the freeze
date or detect reuse across unavailable private runs. Keep TASK-049
validation sealed. A synthetic qualification does not authorize promotion.

Fresh qualification additionally enforces the following, each with a
consumption or identity consequence recorded in the evidence:

- Single use: the packet commitment (SHA-256 over the policy seed and
  questions commitments) is claimed atomically in
  `evaluation/retrieval-task050-v1/consumption/` before any evaluation work.
  A second run with a different output path fails with
  "Fresh qualification packet already consumed". Failed and interrupted
  attempts keep their claim.
- Tokenizer identity: the formal path refuses to run without the `morfeusz2`
  analyzer instead of silently degrading to the regex tokenizer. The executed
  analyzer package version, dictionary identity, tokenizer version and weak
  lexical agreement depth are recorded in the result artifact under
  `tokenizer_identity` before the packet is claimed.
- Executed checkout: `--repository-root` must resolve to the checkout whose
  application code is actually imported, so a clean repository elsewhere
  cannot supply the recorded SHA for different code.
- Frozen model: fresh runs only accept the registered frozen BGE-M3 name and
  revision; arbitrary model overrides are refused because the candidate
  identity stays `bge-m3-v1`.

## TASK-087 — qualification exit status

After saving the report, a fresh run with `--questions` exits 1 and prints
the failed check names to stderr if the fixed candidate was not selected
or any absolute quality, safety or warm p95 check failed. A selected
candidate alone cannot establish that the latency budget was met.
A completed historical `--replay` still exits 0 even for a rejected result.
The separate comparison with the incumbent and sealed validation remain
required before promotion. Preserve the evidence from a failed run and keep
its questions and seed out of subsequent qualification attempts.

## TASK-088 — timing evidence

Both candidate and reference p95 must be finite, strictly positive numbers.
A boolean or a zero placeholder cannot stand in for a measured time.
A measured candidate above the budget remains eligible for quality selection
but fails the absolute latency check. The relative check requires valid
measurements on both sides.

## Test-first slices and measured outcome

The first red test required an explicit structured identifier in returned canonical title/text rather than
accepting a semantic substitute. The second red test required source-native dense/BM25 confidence after scope
validation and proved that the candidate reads unthresholded bounded source rankings before applying its final
abstention decision. The third red test rejected dense similarity with no lexical evidence. Each test was red
before its implementation and green afterward; this proves these local TDD slices, not repository-wide TDD.

Development v1 reached Recall@5 `0.9688`, MRR `0.9297`, no-answer accuracy `0.9519` and p95 `120.84 ms`.
Those observations changed only the predeclared v2 policy. The subsequently committed, independently seeded
single-use qualification produced Recall@5 `0.8594`, MRR `0.8594`, no-answer accuracy `0.8942` and p95
`134.77 ms`; PL Recall@5/MRR were `0.75/0.75`. It therefore failed the unchanged global recall `0.90`, PL
recall `0.85`, no-answer `1.0` and p95 `125 ms` gates. Validation was not opened.

## Before / after

| Axis | Before TASK-050 | TASK-050 result | Decision boundary |
|---|---:|---:|---|
| Selected retrieval | `hybrid-bge-v1` + reranker | unchanged | no promotion or deployment |
| Historical selected p95 | 252.996 ms | unchanged | older TASK-048 frozen packet |
| TASK-049 best no-reranker | 0.8594 Recall / 0.8516 MRR / 0.6042 no-answer / 109.67 ms | superseded as experiment only | physical calibration |
| TASK-050 dev v1 | not available | 0.9688 / 0.9297 / 0.9519 / 120.84 ms | tuning split only |
| TASK-050 qualification v2 | not available | 0.8594 / 0.8594 / 0.8942 / 134.77 ms | historical packet with repeated questions, failed |
| Security/isolation rates | all zero | all zero | ACL and canonical revalidation preserved |
| Knowledge image | 10,613,987,777 B / 13 layers | unchanged | exact selected dependency image |
| Image SBOM / fixed findings | 772 / 0 | 772 / 0 | fresh CycloneDX and fixed-vulnerability scan |
| Candidate cold load / peak RSS | 157.03 s / 3068.26 MiB | 159.91 s / 3557.84 MiB | 8 GiB, 4 CPU, 256 PID, two threads |
| Active reranker idle RAM | about 3.12 GiB | 3.064 GiB fresh sample | remains the quality cost |
| Shared GPU sample after run | not attributable per process | 100% busy / 2.66 GiB VRAM / 61 W | inference and reranker were also active |
| Model/cache revisions | pinned BGE-M3 plus retained rollback revisions | unchanged | no cache or rollback revision deleted |
| Production/public state | unchanged | unchanged | no push, merge, deploy or public endpoint |

The confidence candidate was exercised by bind-mounting exact clean source into the previously selected
PyTorch/ROCm dependency image. That proves local physical behavior but is not a newly built or deployable image.
The unchanged selected image was freshly rescanned; no image-size saving is claimed because the reranker remains.

## Architecture and contracts

- HTTP and MCP contracts remain project-owned. Bearer/OIDC, private HTTP, timeouts, circuit behavior,
  exact-Origin/CORS/CSRF browser protections and public routes were unchanged.
- The gate runs after canonical ACL/scope validation behind the existing `Retriever` port. Mongo remains the
  canonical source; Qdrant remains a rebuildable projection. No Torch, Qdrant or framework type enters a port,
  HTTP, MCP or job contract.
- n8n/HMAC webhooks, transactional outbox, idempotency, retry/dead-letter and bounded SQLite jobs were untouched.
  The repository retains a pragmatic command/query separation; this slice adds no message bus and does not claim
  full CQRS.
- Ports-and-adapters remains accurate for retrieval. The RAG code has bounded domain language and application /
  infrastructure separation, but the repository remains hybrid layered/DDD rather than a fully isolated DDD
  bounded context.
- Existing Cucumber scenarios remain BDD evidence elsewhere. TASK-050 added behavior-named pytest tests, not new
  Gherkin or living BDD documentation.

## Verification and open risks

- Focused: `57 passed`; full backend AI: `745 passed, 11 skipped`, 88.03% coverage; Pylint `10.00/10`.
- Local production contracts: `24 passed`; core, retrieval, response and full Compose renders passed using a
  temporary render-only environment. The two exact temporary files were unlinked after rendering.
- Fresh selected-image SBOM: 772 components; fixed LOW/MEDIUM/HIGH/CRITICAL findings: zero.
- Both physical runs verified isolated Mongo database and Qdrant collection cleanup. Raw reports remain local
  under `/mnt/data/cache/codex` and are hash-bound in the outcome record.

Open risks: synthetic packets do not replace representative independent human labels; the shared GPU sample is
not per-container attribution; the optional confidence policy is not selected or deployed; and the reranker's
RAM/VRAM remains necessary under current evidence. A future removal attempt needs a materially stronger
single-stage semantic representation, especially for Polish paraphrases, plus new human-reviewed development
data and a newly sealed qualification packet—not relaxed thresholds or reuse of the observed packets.

## Prospective refusal check

Run `venv/bin/python -m scripts.review_retrieval DIRECTORY CANDIDATE` from backend-ai on a development directory with report.json and matching cases.jsonl. It exits nonzero on any failed check. Retain the original committed policies and sealed validation data for historical reproducibility. No development result authorizes promotion.

Use the TASK-089 requirements above for new reviews. This screen excludes generated answers.

### TASK-073 development replay

From backend-ai, with the local reviewer already installed, run
`venv/bin/python -m scripts.review_sufficiency TRIAL_DIR margin072 floor071`
on the TASK-072 development trial. This scores document sets before generation.
One wider retry after insufficient evidence increased correct refusals from
70 to 79 of 80 but reduced complete matches from 73 to 51 of 80.
Bypassing review for requests starting with a lookup verb and mentioning
an identifier falsely accepted 32 missing facts in 96 synthetic contrast
queries. A literal lookup pattern passed that narrow test. Require fresh
paraphrases and full retrieval evaluation before considering either change.
Runtime retrieval and access policy are unchanged.

### TASK-074 paraphrase and negative checks

A fresh development replay used 176 queries including 128 newly written cases
and 48 generated controls. The repository baseline returned 49/64 complete
sets and refused 55/112 unsupported queries. Local evidence grading with one
retry reached 53/64 and 112/112. A revised lookup instruction reached 58/64
and 112/112 but falsely accepted five adjacent questions on the previous trial.
An explicit identifier-only simulation found all 16 available records and
refused 32 unavailable records. The simulation assumes the user requests the
record directly. It cannot authorize bypassing evidence checks for free text.
Keep the retrieval release blocked pending independent validation.

### TASK-075 explicit identifier replay

Run the following offline from backend-ai on a synthetic development snapshot.

```sh
venv/bin/python -m scripts.review_sufficiency "$TRIAL_DIR" margin072 floor071 --route
```

With a single structured code, the replay rebuilds BM25 over the scoped snapshot,
checks up to 20 results and requires one exact matching document. The local
intent judge sees the query alone. Use the lexical result only to locate
the record itself. Require a positive evidence judgment even then, and
abstain when that lookup is ambiguous or unsupported. Fact requests use
the original scoped result batches. Reject a batch missing any requested
code before grading. With no structured code, a second local check must
also confirm the same real-world activity and subject. Count lookup
decisions separately from primary and fallback decisions. Without
`--route` the original replay remains available for comparison.

A unique hit in the first 20 results does not prove a global uniqueness
constraint. A code can also appear as a reference in another record.
Preserve tenant, project, version, deletion and ACL checks before grading.
Report original and exploratory results separately. The command cannot
activate a production retriever or change the sealed validation policy.

### TASK-077 CPU reranking and development report checks

Run `venv/bin/python -m scripts.review_retrieval DIRECTORY CANDIDATE`
from backend-ai with the original development cases and retrieval-only report.
The command now verifies the case set, labels, expected versions, hit counts,
refusals and top-five metrics before checking thresholds. Both
`category:adjacent` and `category:fresh-adjacent` identify difficult negatives.
The required 20 per language still apply. Exit 2 indicates inconsistent input,
exit 1 a failed screen and exit 0 a passed development screen.

Count correct refusals on unanswerable cases separately from
`no_answer_accuracy`, which also penalizes refusing answerable questions.
Neither proves that a returned document contains every requested fact.
The report checker can verify recorded results, not reconstruct live authorization
or independently attest timings. Retain the canonical access checks in retrieval.

In a local synthetic trial with 224 questions, CPU BGE-M3 with dynamically
quantized linear layers and mMARCO mMiniLM used scoped BM25 for structured
identifiers and six dense candidates otherwise. A logistic filter used
query features and reranker scores with and without identifiers, trained on
four earlier development pools. The FP32 reranker returned 73/80 complete
sets and refused 105/144 unsupported questions at 109.7 ms p95. INT8 took
61.2 ms but returned only 67/80 complete sets and refused 101/144.
Unfiltered FP32 top five contained all 80 complete sets but produced 96
unsupported matches. This experiment used one warm pass, with only eight
adjacent negatives per language. Keep these experimental models out of
runtime. No release decision follows from a faster ranking step.

## TASK-101 — opt-in evidence review

For local development only, pass an EvidenceRetriever as the retriever of
RagAnalysisService. Wrap an existing canonical ACL-filtered retriever, never
a raw projection. The local adapter is an explicit choice for synthetic data
on the loopback server. Do not send private production documents to this
development reviewer.

```python
from app.rag.application import RagAnalysisService
from app.rag.evidence import EvidenceRetriever
from scripts.local_evidence import review

candidate = RagAnalysisService(
    EvidenceRetriever(canonical_retriever, review), generator, fallback_classifier,
)
```

The reviewer sees the question and numbered passage text. It can remove hits
but cannot supply documents or reorder them. Every selected passage needs a
literal quote visible in the search preview. A valid empty list abstains.
Treat reviewer failures as failed requests in evaluation, even when the answer
service safely declines through the reranker-unavailable path. Never count them
as correct abstentions. Capture retrieval time inside the wrapped retriever and
end-to-end time outside the wrapper on the same request for prospective v4 runs.

Quote presence does not establish entailment. The downstream answer can
still introduce unsupported claims. Review those separately. This candidate
is not part of the default bootstrap or the frozen TASK-050 evaluation.
