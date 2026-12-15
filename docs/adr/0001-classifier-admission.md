# 0001. Classifier admission

Status: Proposed

## Context

A digest-approved classifier loaded in production with a development evaluation of 32 synthetic examples. Four of eight Delegate examples went to Do Now. Checksum integrity alone cannot establish suitability.

## Decision

Require a passing production report bound to the approved evaluation digest and recheck the independent evaluation against the artifact index before loading weights. The existing time-limited owner exception must match the specific artifact and deadline. Never enable it to migrate a development model.

Retain the four-class MiniLM head. Run the following in backend-ai with the pinned snapshot cached locally.

```sh
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 venv/bin/python -m scripts.compare_classifiers
```

Mean results from five grouped training rotations over 40 records, with the same 32 development examples each time.

| Variant | Accuracy | Macro F1 | Delegate recall | Brier |
|---|---:|---:|---:|---:|
| TF-IDF logistic | .750 | .746 | .800 | .586 |
| MiniLM centroid | .763 | .757 | .500 | .589 |
| MiniLM logistic | .794 | .778 | .400 | .403 |
| MiniLM MLP | .800 | .773 | .375 | .314 |
| MiniLM independent axes | .669 | .642 | .225 | .525 |

The MLP has the lowest Brier score among these five variants. Compare the hybrids below on a fresh independent evaluation before changing the deployed head. These rotations reuse the same 32 development examples. Brier is a probability scoring rule and does not measure calibration alone.

### Additional offline experiments

Run from backend-ai with the pinned encoders cached locally and the thread settings above. The extra data is a synthetic training supplement of 20 paired PL/EN scenarios, including identical titles with different context. Translation pairs stay together. The original training file and release artifacts remain unchanged.

```sh
venv/bin/python -m scripts.compare_classifiers --with-bge
venv/bin/python -m scripts.compare_classifiers --with-bge --extra-training benchmarks/context_training.json
```

| Encoder and features with logistic regression | Training pool | Accuracy | Macro F1 | Delegate recall | Brier |
|---|---:|---:|---:|---:|---:|
| MiniLM + words + character fragments | 40 | .894 | .892 | .875 | .315 |
| MiniLM + words + character fragments | 80 | .900 | .896 | .850 | .237 |
| BGE-M3 + words | 40 | .925 | .925 | .875 | .329 |
| BGE-M3 + words | 80 | .938 | .936 | .825 | .249 |
| BGE-M3 + character fragments | 40 | .925 | .924 | .900 | .348 |
| BGE-M3 + character fragments | 80 | .931 | .928 | .800 | .259 |

Each rotation fits on 24 or 48 examples and reserves equal halves of the remainder for early stopping and calibration. The split changes with pool size. All three hybrids lost Delegate recall with the larger pool. Selecting against this repeatedly inspected smoke set can overstate generalization.

### Runtime and boundaries

A local two-CPU affinity probe of the 40-row MiniLM hybrid measured warm p95 of 27.2 ms with PyTorch FP32 and 3.4 ms with dynamic ONNX INT8. Four concurrent callers measured 76.4 and 18.3 ms respectively. The quantized encoder changed one of 160 predictions. Peak process RSS was about 671 MiB for ONNX INT8, excluding HTTP and service initialization. These encoder measurements exclude the HTTP service. Retain the single Compose startup. The AI gateway handles routing and allowed hosts, the classifier owns its approved artifacts, and the worker and knowledge service share Qdrant for asynchronous ingestion and search. Combining those roles couples their memory limits and failure handling. Keep the existing retrieval policy pending fresh qualification under [TASK-050](../ai-rebuild/retrieval-task050.md).

Description context is opt-in and follows the annotation input format. Due dates, delegation state and matching owned tasks remain local guidance. The draft form leaves uncertain decisions to the user. No user correction enters training automatically. Startup rechecks recorded metrics against active promotion thresholds, including the operating points for confidence and semantic leakage.

### Offline candidate preparation

From `backend-ai` with development dependencies and the pinned MiniLM snapshot in the local Hugging Face cache, use a fresh directory outside the running service.

```sh
HF_HUB_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 venv/bin/python -m scripts.prepare_hybrid /tmp/new-candidate
```

This builds a development candidate. For independent evaluation use a different fresh directory and append `--approved-evaluation /path/to/frozen.json --sha256 "$LOCAL_MODEL_APPROVED_EVALUATION_SHA256"`. Check the digest against the independent approval record. The builder never updates a live pointer. It has no loaded incumbent, so compare to the incumbent on the same frozen data before approving any replacement. The serving process follows one generation pointer. It checks the JSON head, ONNX graph and tokenizer and exercises inference before reporting readiness.

To reproduce a previously evaluated candidate, supply the complete private
training array with its separately recorded byte digest. Include all supplements,
language labels and semantic group IDs in the original order. This replaces
the default training inputs for this offline build only. The ordinary startup
and the approval checks are unchanged.

```sh
umask 077
HF_HUB_OFFLINE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 venv/bin/python -m scripts.prepare_hybrid "$NEW_DIR" \
  --training-snapshot "$PRIVATE_TRAINING_JSON" --training-sha256 "$TRAINING_SHA256" \
  --approved-evaluation "$PRIVATE_EVALUATION_JSON" --sha256 "$LOCAL_MODEL_APPROVED_EVALUATION_SHA256"
```

Compare encoder, tokenizer, head, index items and predictions. Generation IDs
and timestamps change on rebuild. Never reuse an earlier pointer approval.
Compare against an immutable copy of the actual serving model separately.
A ready incumbent can have `data_stale` set when feedback has changed. Check
the training snapshot pairing separately before rollout.

The INT8 encoder runs on CPU. Fit word and character TF-IDF and logistic regression separately in each of five grouped folds. Fit temperature on predictions for held-out groups and refit one head on all 80 training rows. No cross-validation models are served. On the reused 32 development examples 31 predictions were correct, including all 24 accepted suggestions. The 40 original and 40 supplemental rows are distinct from this development set.

The confidence threshold for Delete is the higher of 0.98 and the configured global threshold. Apply it in inference and evaluation. Reject production reports without this policy or with any accepted Do Now to Delete confusion. A low-confidence quick suggestion preserves the draft. Choosing a quadrant never deletes a task.

### Classifier memory

Use `AI_CLASSIFIER_MEMORY_LIMIT=1920m` for one INT8 worker with OCR and two CPUs. The running environment needs a separate update before rollout. Earlier isolated 768 MiB runs failed at 12 and 40 MP. A repeat with the current source, swap disabled, two dense 40 MP pages and four concurrent classification clients peaked at 1494.78 MiB under 1536 MiB. This exceeded the previous 1208.11 MiB observation. The next 128 MiB increment allowing at least 20% spare capacity is 1920 MiB. Three checks at this limit peaked at 1241.18, 1195.74 and 1208.26 MiB, the last using the refitted head. These synthetic tests exclude the gateway. Repeat with representative uploads before promotion.

### Local machine review

For an offline comparison with no manual labels, run from `backend-ai` with the local MiniLM snapshot cached and both artifact directories already prepared. The first directory is a new private report directory outside the repository. The other paths refer to immutable local copies of the generations under comparison.

```sh
HF_HUB_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 venv/bin/python -m scripts.machine_review /tmp/eisenhower-review /path/to/legacy /path/to/hybrid
```

This optional diagnostic requires the three installed Lemonade models in `app/evaluation.py` on loopback port 18335. It sends only numbered task/context pairs from two fixed synthetic pools (240 primary tasks and 80 separate challenge tasks). Each model sees a different order with no classifier predictions, internal strata or other votes. Run the same command after interruption to reuse completed batches. A finished report is never overwritten. Append `--output second.json` to rescore in the same directory. Checkpoints bind reviewer identity, ordered IDs and prompt hashes. Primary batches stay in the original directory and challenge batches live under `challenge/`. Missing batches require local models. Keep both sets of checkpoints private.

Each classifier is scored with context and with just the title. Both use the same context-aware panel reference, so the latter measures information loss when context is unavailable. The machine verdict requires every language and aggregate slice for both input formats on both pools to pass. Reports use the actual confirmation decisions before probability rounding. Check `classifiers[].machine_verdict.failures` even if the command exits successfully. A successful command means that the report was computed.

On the 80 new synthetic tasks the existing INT8 candidate agreed with the panel on 57 titles alone and 76 titles with context. The panel was unanimous on 74 tasks. On the primary pool both formats matched 216 of 238 majority decisions. Neither pool establishes accuracy on live tasks. Web and mobile suggestions use only the title by default. Mobile offers an explicit one-time contextual suggestion, labels abbreviated descriptions, and leaves the saved description intact.

The local report records pairwise agreement, Cohen's kappa, majority labels, unresolved IDs, per-language metrics and artifact hashes. Three different votes count as unresolved and are excluded from both classifiers' denominators. Treat this as model agreement only. Shared biases can survive unanimous votes. Keep all machine labels away from training, tuning, human reviewers and production approval. A human pass must stay blind. If these examples influence model development, reserve a new independent pool for final qualification.

The diagnostic requires at least 90% agreement among accepted suggestions and zero accepted Do Now to Delete confusions for each language and input mode. Titles may abstain more often. With descriptions the screen requires 60% automatic coverage, macro F1 of 0.80 overall and 0.77 per language, and ECE at most 0.10. Low coverage on ambiguous titles is reported separately. The production check still requires the full evaluation, including class scores, calibration, leakage and baseline comparison.

### Frozen panel evidence

The alternative to the [human packet](../../backend-ai/evaluation/production-v1/annotation-guide.md) uses three blind local reviewers. Commit the SHA-256 of a new private JSONL pool before scoring. Each row has only id, language, task and context. Use an independent source and keep the pool outside the training and development sets. Record the actual generator identifier. Run from backend-ai.

```sh
umask 077
venv/bin/python -m scripts.machine_review "$PRIVATE_DIR" --freeze-pool "$POOL" --pool-sha256 "$POOL_SHA256" --generator "$GENERATOR"
```

Use a separate checkpoint directory for each reviewer configuration. The CLI rejects repeated normalized titles before collecting votes. Append `--exclude-pool /path/to/earlier.jsonl` for each earlier private development pool. Keep the original pools with their input digests. Weak agreement reports identify the reviewer pairs, raw agreement and kappa without task text.

The command creates machine-evaluation.json exclusively. Checkpoints allow resuming a failed collection. Retain the output in private storage and pin its digest independently. The panel evidence contains the source rows and all votes. The classifier replays majority decisions at training and load. Three-way splits are excluded only after all three pairwise agreement checks on the complete pool. Require raw agreement and Cohen’s kappa of at least 0.80 per pair, 95% majority support, 240 distinct contexts, at least 240 resolved examples and at least 30 per language and class. Both input formats must pass the selective accuracy and unsafe-discard checks in each language. The coverage requirement applies to contextual inputs. Repeated templates can still inflate results. The source identifier is declared by the operator and the reviewers can share biases. Keep development reports and inspected pools out of independent qualification.

### Repeated reviewer checks (TASK-075)

The freeze command automatically runs Gemma and Qwen once and GPT-OSS three times. Each pass covers all rows in a deterministic permutation, using seeds 0 through 4 in that order. Preserve a new private checkpoint directory per pool, prompt and model configuration. No new runtime settings are required. The single-pass diagnostic command remains available to compare historical results.

The three GPT-OSS passes yield one vote per task. If the two additional passes agree they determine that vote. Otherwise retain the first vote. A three-way split therefore retains the first vote and counts against stability. More than 5% three-way splits reject the panel. This test measures absence of a majority, not unanimity. Review the stored unanimity count, changes and first-pass agreement as well. The original and repeated ballots remain bound to the evaluation digest and are replayed at load. Existing evidence without repeat ballots retains its original evaluation semantics.

The final agreement check still compares three distinct models with all original thresholds. The repeats cannot increase GPT-OSS's weight or omit difficult cases. A technical retry can resume from valid checkpoints. Do not retry a completed evaluation to select a favorable outcome.

### Priority clarification (TASK-073)

Clients use existing class scores to ask a question on title-only input. Sharing a description is optional and bounded by the 500-code-point input limit. Only an accepted contextual prediction with a majority score can skip the question, subject to confirmation, delegation, deadline and Delete safeguards. Invalid scores or an ambiguous cutoff fall back to manual selection. Choosing a quadrant changes priority flags only.

From backend-ai run `venv/bin/python -m scripts.conformal_review EVALUATION PAIRS ARTIFACT` on development evidence. Group translated pairs together. On 271 previously examined machine-labelled examples the expanded candidate matched 183 titles first and 237 within two. At nominal 90% coverage, conformal sets included the target 250 times but needed three or four options 111 times. These offline sets do not drive the UI or establish production accuracy.

### Confidence with incomplete input (TASK-074, TASK-076)

For a generation evaluated by the machine panel, the minimum title confidence is the higher of 0.98 and the configured threshold. A non-empty title followed by the existing `\nContext: ` separator and a non-blank description uses the configured contextual threshold. Delete always requires at least 0.98. Compare probabilities before rounding. Training, inference, diagnostic scoring and admission must agree. Older panel reports using a lower title threshold require re-evaluation. Legacy artifacts without a machine panel retain their previous policy. A rejected candidate must never change the active decision policy.

On 270 majority decisions from 136 new synthetic PL/EN pairs, raising title confidence alone left the previous expanded head at 18 correct out of 22 accepted. A development trial added title-only and contextual versions of 271 historical examples to 120 training rows. Both translations and input formats shared calibration groups. With default logistic regularization, 48/49 accepted titles and 210/213 accepted contextual predictions matched. Coverage was 18.15% and 78.89%. These are selection results. Verify the frozen head against untouched evidence before promotion. Do not reuse the historical training pool for qualification. Keep machine ballots, training supplements and candidate weights private.

TASK-075 exposed three incorrect accepted Polish titles at confidence 0.9707–0.9789. With the new floor, the same selection sample retained only 8/148 Polish titles and 17/149 English titles. Report coverage alongside accuracy and keep the draft available for clarification. Treat this sample as development evidence only. Keep the contextual threshold, the 90% selective accuracy requirement per language and input mode, and the 60% minimum contextual coverage.

## Consequences

Neither evidence path authorizes a release. Require a newly evaluated artifact, approved pointer and frozen evaluation together. Exercise readiness and an authenticated classification in an isolated candidate before promotion. Preserve the previous release and paired artifacts for rollback. Changing only a filename, digest or profile cannot qualify an old model.
