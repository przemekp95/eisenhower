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

The head has the best observed calibration score and accuracy. Test logistic regression and delegation errors again with human labels. These rotations do not constitute independent production evaluations. Description context is optional and bounded. Overdue warnings stay local. No user corrections enter training automatically.

## Consequences

Block deployment until two humans complete the [blind packet](../../backend-ai/evaluation/production-v1/annotation-guide.md), agreement and adjudication pass, and the newly evaluated artifact, approved pointer and frozen evaluation are installed together. Exercise readiness and an authenticated classification in an isolated candidate before promotion. Preserve the previous release and paired artifacts for rollback. Changing only a filename, digest or profile cannot qualify an old model.
