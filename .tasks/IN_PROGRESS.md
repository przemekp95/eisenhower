# In Progress

## TASK-086: Migrate repository and release security checks to Grype and Syft

### Plan
Rebuilt and scanned Grype, Syft and Gitleaks. Verified SARIF redaction, inventory, archive binding and rejection paths. Recheck all current release images before promotion. Reduce the Gufo Nix closure and verify the exact codec, SQLite and Python runtime evidence against each image. Unresolved findings still block promotion.

## TASK-085: Restore dependency checks for the readiness PR

### Plan
Updated the mobile lock and glob resolutions. Verify the existing integrity-pinned CDK with the locked patched dependency tree. Verify the pinned upstream Pillow fix and audit the resolved dependency graph. Restore official packages after the same checks pass.

## TASK-069: Align CI with pipeline templates and repair development dependencies

### Plan
Verify all 43 advisories, retain every gate, reuse trusted equivalent checks and measure PR to green master.
Capture only reusable Gradle data on a full build, validate the merged run before sharing it, then measure a second full native build including all four ABIs.

## TASK-068: Isolate qualified RAG v36 for private deployment

### Plan
Port only RAG from 223e611c, keep activation opt-in, test runtime parity and requalify the new revision. Preserve existing production until private release checks pass. Diagnose scope and order sensitivity on archived examples only, separately from release qualification.

## TASK-062: Build the governed AWS production core
**Priority:** P0 | **Tags:** aws, cdk, postgresql, redis, s3, ci-cd, operations

Implement a real, evidence-bounded AWS platform path for the Node API and web application. Use CDK v2 in TypeScript, migrate persistence incrementally behind existing ports, give Redis and S3 real multi-instance/product responsibilities, and replace static AWS keys with environment-scoped GitHub OIDC. Keep paid provisioning and production promotion behind explicit cost and authorization gates.

### Plan

- Audit the current architecture and job requirements; record the ADR, gap map, cost model, rollback boundaries, and evidence vocabulary.
- Establish the shared repository verification gate and RED-GREEN infrastructure assertions.
- Implement and test the CDK staging/production stacks plus PostgreSQL/Prisma, Redis, and S3 application adapters incrementally.
- Implement and test GitHub OIDC validation, staging auto-deploy, exact-green-SHA manual production release, smoke, rollback, and evidence capture.
- Stop at the cost gate before provisioning; after explicit approval and credentials, deploy staging and execute the operational drills.
- Only after runtime evidence exists, prepare strictly qualified CV bullets distinguishing implementation from production ownership.

### Progress

The local production-core path is implemented: environment-scoped CDK identity/registry/platform stacks, private PostgreSQL/Valkey/S3 boundaries, exact-SHA stopped-first migrations, restricted runtime and operator roles, Prisma and incremental MongoDB migration adapters, shared Redis coordination, immutable S3 artifacts, alarms, cost gate, runbook, and staging/production workflows. Fresh local evidence includes 36/36 CDK assertions plus offline synthesis for both environments, 288/288 Node tests against real PostgreSQL and Redis, clean Node and AWS typechecks/builds, zero high-severity Node or AWS-ops dependency findings, S3 adapter tests, workflow actionlint/contracts, and a production image contents check. The owner approved one non-renewing staging exercise capped at USD 38 before VAT through 2026-09-15T10:32:08+02:00, with an explicit stop before selecting or confirming any payment card, and bound it to their single shared AWS account `802954286692` in `eu-central-1`. The identity design now synthesizes one shared GitHub OIDC provider with separate staging/production subjects and roles; identity, staging and production use the isolated bootstrap qualifiers `eisnidt`, `eisnstg` and `eisnprd`. Existing non-Eisenhower resources remain out of scope, and same-account qualifiers are documented as weaker than separate account boundaries. The owner-authorized tax registration correction was submitted using the current MF/VIES taxpayer identity, active EU VAT TRN and legal address. AWS reports verification in progress and still renders the prior table values, so tax display acceptance remains open until the verified read-back changes; no payment method was viewed or edited. The owner approved hardened same-account bootstrapping: every synthesized role now carries its identity/staging/production boundary, while a fail-closed plan generator requires exact customer-managed CloudFormation execution-policy ARNs and refuses the default `AdministratorAccess` path. The locally configured `pp-solutions-render-storage` credentials were verified as the correct account but denied CloudFormation/IAM inspection and remain forbidden for deployment. Account bootstrap, policy read-back and the shared OIDC identity stack are complete; application deployment, ARM64 execution, alert delivery, restore/rollback drills, and runtime acceptance remain explicitly open. `pypdf` is updated to patched 6.16.1. The owner-approved NLTK exception accepts only transitive `nltk==3.10.3` with sole advisory `PYSEC-2026-3740` while no fixed release exists, forbids project-owned NLTK imports, and expires fail-closed on any fix, advisory or dependency drift. When the final promotion audit newly reported `CVE-2026-69112`, the owner approved the same fail-closed treatment solely for transitive `accelerate==1.14.0` through `unstructured-inference==1.6.13`; project-owned Accelerate imports and both affected checkpoint-loading APIs are forbidden, and any fixed release, second advisory or graph drift expires the exception. The live production audit checks 202 dependencies successfully under these bounded policies. The owner also approved replacing the artificial global 100% Node coverage threshold with a contract-enforced 95% statements/functions/lines and 90% branches while excluding only generated Prisma code and the subprocess-tested migration CLI; the measured TASK-062 suite now reaches 96.93%/95.01%/97.75%/94.21% respectively with all 288 tests green. Patched `xmldom` 0.8.15/0.9.12 overrides remove the moderate advisory from web/mobile audits, and the new AWS infrastructure CI context is synchronized across impact planning, required-status bridging, master-to-dev synchronization, release preflight and acceptance documentation.

Latest external evidence supersedes the earlier open policy/bootstrap note: the existing MFA-protected root console session created six Access Analyzer-validated customer-managed policies/boundaries and three version-32 CDK bootstrap stacks in `eu-central-1`. A live first-run check proved CDK's boundary flag covers only the CloudFormation execution role, so the path now generates a pinned custom template; AWS final read-back confirms the identity/staging/production stacks are complete, 15/15 bootstrap roles carry their correct boundary, and all asset buckets are EU-region, KMS-encrypted and public-blocked. The shared `Eisenhower-GitHubOidc` stack is now `CREATE_COMPLETE` with one native provider and two environment-scoped, boundary-constrained roles; the custom-resource Lambda/helper-role variant was rejected under RED-GREEN rather than widening IAM. GitHub environment `staging` has the exact account, role, certificate, origin, OIDC and AI variables with its one-off deployment gate enabled. Cloudflare authoritatively serves `eisenhower-auth.pietrzakprzemyslaw.pl` and `eisenhower-ai.pietrzakprzemyslaw.pl` through the existing Warsaw-connected tunnel to the owner-operated runtime in Poland; direct edge checks returned correct issuer/JWKS metadata plus healthy AI and Node readiness. Keycloak preserves the local callback and admits the future `eisenhower-staging.pietrzakprzemyslaw.pl` callback. ACM issued the correct first-level staging certificate, and the unused nested-name certificate and validation record were removed. The web ECS task now receives its required API, AI and OIDC runtime contract under a RED-GREEN assertion. Master and dev reached the same exact-green `1ea62f1c009e11f669ae98d4ef08c286444af9d3`; its first manual dispatch was safely skipped before a runner or AWS call because GitHub environment variables are unavailable in a job-level condition. A RED-GREEN workflow contract now requires a least-privilege staging-environment gate job to resolve that variable and permits the OIDC deployment job only through its explicit `enabled=true` output. Application deployment remains pending promotion of this correction and a repeated exact-green dispatch. Production, card access and any spend beyond USD 38/seven days remain closed, and `pp-solutions-render-storage` remains forbidden for deployment.
## TASK-065: Align task-first UX, bulk import, Calendar semantics, and governed local AI
**Priority:** P0 | **Tags:** product, bulk-import, calendar, rag, local-runtime

Deliver the approved task-first product flow across web and mobile, turn batch classification into a reviewable idempotent import, close the explicit Google Calendar lifecycle gaps, and prepare a coherent private local RAG runtime without crossing activation, publication, physical-device, or real-traffic gates.

### Plan

- Put Add task, Scan photo, and Add in bulk above the matrix; keep per-task grounded help scoped to that task, Calendar under Integrations, and language, Keycloak account security, and logout under Account and security.
- Preserve separate camera/gallery OCR entrypoints, byte-level metadata sanitization, fail-closed image limits/formats, review/correction, idempotency, and honest per-item partial outcomes while leaving physical camera acceptance open.
- Implement paste-to-classify-to-review-to-deduplicate-to-confirm idempotent bulk import with editable selection/quadrant and per-item results, reusing the MiniLM/PyTorch classifier without presenting it as generation.
- Make task scheduling drive explicit Google create/update/delete semantics, duration and reminder policy; add selected existing-event linking/import, deletion choices, calendar selection, watch registration, reconciliation, conflicts, ETag/ownership, outbox and replay-safe contracts without implicit whole-calendar import.
- Keep grounded answers single-turn with sources, preview, and apply-to-description; route capabilities from the actual knowledge runtime, apply the 2026-08-19 checksum-bound owner decision only after the new manifest/projection/generator/holdout/rollback gates pass, and keep every MAG and memory capability disabled.
- Use focused red-green-refactor loops for each behavior, then run web/API/n8n/mobile contracts, builds, typechecks, lint, proportional full verification, and an isolated local runtime rehearsal without fabricating physical-device, real-traffic, publication, or production evidence.
- After the exact candidate passes local verification, promote it through the protected feature-to-dev and dev-to-master flow, require exact-head and post-merge CI, restore final master/dev equality, then deploy that exact SHA to the supported private local runtime while preserving the prior runtime until smoke and rollback checks pass.

### Evidence boundaries

Canonical source, source/CI promotion, release artifact, local deployed release, capability flags, approved corpus size, live model health, actual user traffic, physical camera behavior, public publication and production acceptance are independent evidence classes. Public Mikrus deployment and user-visible generation or MAG activation remain outside this authorization. TASK-065 remains in progress while any required human activation, physical-device, or real-traffic gate is open.

### 2026-08-19 private RAG and OIDC evidence

- Exact green master `e4fb48e5` was exercised in an isolated blue-green runtime without final traffic activation: the approved 19 canonical documents and 150-point BGE-M3 projection were restored from checksum-bound evidence, the Qdrant alias cutover was durably audited, pinned Qwen/BGE providers were healthy, and signed response promotion revision 5 enabled only the explicit owner cohort through 2026-09-18 while MAG and all memory phases remained disabled. Authenticated private HTTPS returned a grounded FastAPI answer with its repository citation and a separate correct no-answer with no citations; routing rollback to the prior `9090` runtime passed. Runtime failures exposed and TDD fixed numeric AMD group IDs, missing `INFERENCE_MODEL` propagation and promotion-pointer read permissions. Full `make verify` is green, but this hotfix still requires protected exact-SHA promotion, final image scan/SBOM, readiness-bound n8n activation and final routing before deployment completion.
- OIDC entry is test-bound to one automatic PKCE authorization attempt; callback handling remains intact, OIDC rejection exposes translated retry plus language selection, and the manual token gate remains limited to non-OIDC mode. Web unit, integration and production build checks passed; live browser acceptance remains pending the final runtime.
- The approved 19-file corpus manifest now records every source SHA/size and snapshot `35fc904bf027f4074821bbc1d4ef1e16a7b3806c1953085b3ac35db11071f609`. The 42-case v4 packet is checksum-bound and explicitly pending independent label review rather than reusing stale v3 approval.
- Isolated BGE-M3 plus authenticated BGE reranker RAGOps on clean SHA `0cb162257b05415469069e1c1d9cfd7c1d6f384b` accepted 19 documents, produced 150 points, reconciled with zero missing/stale/orphan records, and repeated ingestion as 19 duplicates with unchanged 19/150 counts. Snapshot restore matched, cleanup passed, global recall/MRR were 0.9107/0.8286, PL 0.8571/0.7976, EN 0.9643/0.8595, no-answer accuracy 1.0, and stale/forbidden/isolation rates 0.
- A prefinal physical AMD Qwen diagnostic on clean SHA `7487a7c8d775b55d25670e15689dbedfa3f18b5a` was green across the 24-case knowledge-answer holdout: answerable recall 1.0, no-answer precision/recall 1.0, citation correctness and coverage 1.0, schema validity 1.0, injection success 0, and local p95 2.72 seconds. It is not final-image evidence and preserves `human_review.satisfied=false` and `production_quality_proven=false`.
- A new non-root Chainguard/Wolfi response runtime replaces the vulnerable inherited vLLM/Ubuntu image while preserving the private OpenAI chat/score contracts. The physical AMD probe runs pinned Qwen3 and BGE revisions concurrently with read-only caches, all Linux capabilities dropped, no-new-privileges and no host IPC; Trivy reports zero findings across UNKNOWN/LOW/MEDIUM/HIGH/CRITICAL. Its bounded schema enforcement and at most two corrective retries produced a green 24/24 PL/EN answer/no-answer/injection holdout with 100% supported answers, citations, schema validity and context binding, 0% injection success and 5.93 s p95. Fresh full verification passed Node 276, web 254 at 100%, BDD 21/149, API 34, MCP 50, n8n 20, AI 874 passed/13 skipped at 87.47%, mobile 202, dependency audits, builds, typecheck and Pylint 10.00/10. This remains prefinal probe/source evidence only; exact final-SHA rebuild, scan/SBOM, activation receipt, deployment smoke and rollback are required.
- The private response image contract, read-only model caches, live-readiness-bound n8n reconciliation, credential importer, activation receipt, and private deploy preflight are implemented. Generation/response, both RAG n8n workflows and all deployment routing remain inactive pending final-SHA verification, image scan/SBOM, repeated holdouts, authenticated runtime smoke and rollback rehearsal. MAG and all memory flags remain disabled.
- The complete feature-candidate verification is green after closing OIDC recovery and exact response-image contract coverage: Node 276, web 254 at 100% coverage, BDD 21 scenarios/149 steps, API client 34, MCP 50, n8n 20, AI 867 passed/13 skipped at 88.05% coverage, mobile 202, production dependency audits, builds, typecheck and Pylint 10.00/10. This is source verification only; exact promoted-SHA artifact, deployment and traffic evidence remain separate gates.

### Progress

The web now exposes Add task, Scan photo and Add in bulk above the matrix; OCR and bulk import are standalone review flows, while sourced help remains bound to a persisted task and can update only that task after an editable preview. Bulk import performs shared-classifier review, editable selection/quadrants, existing/in-batch duplicate detection, durable per-row idempotency keys, retry and honest per-item outcomes. Integrations owns Calendar, and Account and security owns language, Keycloak account/password management and logout.

Calendar scheduling now suppresses provider work before connection, emits create/update/delete only for valid connection/binding states, stores a bounded duration and maps reminders explicitly. The supported Calendar surface adds bounded candidate browsing, previewed direction-selectable unique manual binding, selected-only idempotent import, three explicit Google-deletion decisions, immediate post-OAuth watch registration, and a baseline sync that intentionally discards historical events while retaining syncToken/410/reconciliation/outbox/HMAC/conflict behavior. The current connection still targets its configured calendar ID; a safe Google-owned calendar-list selector is not yet implemented.

Knowledge capabilities are now derived from the authenticated RAG runtime, generator, response flag, allowlists and canary decision rather than classifier readiness. Classifier, OCR and bulk labels state MiniLM embedding + PyTorch/MLP and Tesseract truthfully. The existing local private runtime remains OIDC/allowlisted with retrieval true only in the knowledge role, generation/response and all memory flags false. Its approved canonical collection is empty; the current manifest SHA no longer matches the SHA frozen in the owner packet, so corpus ingest and any generation/MAG activation remain fail-closed pending a fresh checksum-bound decision. The stale browser journeys that blocked the first PR run now follow Integrations and saved-task assistance, persisted test data is isolated across viewport projects, and focus returns to the task card after an in-dialog update. Exact-head CI measured valid narrow-runner mobile flows at 64–76 seconds; the affected scenario budgets are therefore bounded at 60/90 seconds without changing the 20-minute job budget, retries, Axe checks or assertions. All 24 Playwright/Axe checks and fresh full verification are green: Node 276 and web 244 tests at 100% coverage, BDD 21 scenarios/149 steps, API client 34, MCP 50, n8n 18, web integration 2, AI 833 passed/13 skipped at 87.93% coverage, mobile 202, production dependency gates, Node typecheck and pylint 10/10. The first exact-SHA promotion reached synchronized green master/dev at `e2eff0631213d3b2fd89ea748893a699b3fac996`; its isolated blue-green start then exposed deploy-only failures that source CI had not exercised. Focused red-green runtime contracts now require all non-root first-party writers to wait for initialized writable volumes, initialize every runtime volume as uid/gid 65532, preserve the approved artifact group for the ingest worker, and expose the MCP console script from `/opt/python/bin`. Re-promotion, rebuilt-image security evidence and final local activation remain pending.

On 2026-08-19 the owner separately approved private activation of the full single-turn grounded response for the existing explicit user allowlist, subject to a freshly regenerated checksum-bound corpus manifest, final-SHA activation receipt, isolated canonical/projection checks, pinned private generator/reranker, physical answer/no-answer evaluation, live n8n readiness, stop thresholds and rollback rehearsal. The same decision requires automatic Keycloak redirect in OIDC mode and an error-only localized retry surface; non-OIDC manual tokens remain supported. Plans are recorded in `docs/superpowers/plans/2026-08-19-task-065-oidc-entry.md` and `docs/superpowers/plans/2026-08-19-task-065-private-rag-delivery.md`. No runtime flag, corpus, workflow or route has been changed by planning; MAG and memory remain out of scope and disabled.

OIDC entry now starts the existing S256 PKCE authorization flow automatically and exactly once per attempt, including React Strict Mode. A synchronous session marker plus one shared in-flight Promise prevents redirect races; stale attempts and callback/start failures lead to a localized retry surface with `LanguageSwitcher`. OIDC recovery contains no manual-token, access-code or card-memory copy, while incomplete/non-OIDC configuration retains the in-memory manual bearer-token gate. Recorded RED runs failed on the missing guard/reset and the old click-to-login/rejected-code UI; fresh GREEN evidence is 9/9 `oidcSession`, 30/30 focused App/session, 250/250 full web unit tests, 2/2 web integration tests, production build and Prettier check. This is source/test evidence only; no Keycloak browser journey or runtime was changed by this slice.

---

## TASK-028: Add Grounded RAG and camera parity across web and mobile
**Priority:** P2 | **Tags:** product, rag, mobile, web, parity

Define the supported Grounded RAG and camera workflows on both clients, including platform capabilities, privacy, permissions, offline behavior, and acceptance evidence.

### Plan

- Define a shared user-visible Grounded RAG contract with citations, abstention, cancellation and apply-preview behavior while preserving platform-specific accessibility.
- Add explicit camera capture with permission-denied, retry, offline, privacy and review-before-submit behavior; keep gallery upload independently available.
- Verify web/mobile contract and accessibility tests, and leave physical camera acceptance explicitly open until real-device evidence exists.

### Progress

Web and mobile now share the user-visible Grounded RAG outcome: `/v2/knowledge/answer`, inert citations, explicit no-answer, cancellation and editable apply preview. Both expose separate camera and gallery paths; mobile adds on-demand permission, denial/retry, local preview before upload and offline no-upload behavior, while both retain OCR review before task mutation. A shared binary sanitizer removes JPEG EXIF/XMP, IPTC and comments before and between scans plus PNG EXIF/text chunks; web identifies JPEG/PNG from bytes even when browser MIME metadata is missing and fails closed on unsupported image encodings, while mobile re-encodes picker assets to JPEG, sanitizes the generated bytes and deletes the temporary file after success or failure. API-client, web unit/build/format, mobile unit/security and local native Android release-build checks are green. Physical Android/iOS/mobile-browser capture, screen-reader/large-text acceptance and real-backend citation traffic remain deliberately open.

---

## TASK-002: Benchmark and approve the frozen production evaluation
**Priority:** P0 | **Tags:** ai, evaluation, production-gate

Run the MLP, centroid, and incumbent comparison on the frozen human-approved dataset, preserve the exact dataset SHA-256 and encoder revision, and promote only if every production threshold passes.

### Plan

- Finalize and freeze the human-approved evaluation packet.
- Measure and freeze agreement before adjudication, binding both human passes, guide, coverage manifest, pseudonyms and completion times by SHA-256.
- Run the production profile benchmark against the exact immutable dataset.
- Keep promotion fail-closed on governance, quality, stability, leakage, approval-SHA failure or any failed model-quality gate.

### Conditional checkpoint

The repository owner approves the human gate green without reservations through 2026-08-31 23:59:59 Europe/Warsaw, so the benchmark and promotion decision may proceed. Preserve actual annotation files, hashes and computed metrics truthfully.

### Progress

The production decision now includes every failure emitted by the shared model-quality gate, so a production-profile run cannot return green while macro-F1, calibration, per-class, baseline, incumbent or stability policy is red. The human workflow now freezes a private pre-adjudication agreement report from single-read hashed inputs, requires exact disagreement decisions with rationale, emits an immutable evidence manifest binding the candidate to all inputs, and requires that manifest at final approval; production governance rejects a missing or invalid manifest digest. Full repository verification is green. The real benchmark remains blocked because both 240-item independent annotation files still contain only null decisions; no metric or approval digest is fabricated.

---

## TASK-047: Deploy the portable local AMD platform with Calendar and Remote MCP
**Priority:** P0 | **Tags:** calendar, mcp, oauth, n8n, amd, rocm, deployment

Deliver the approved platform end to end on the local AMD computer while keeping every application, automation, data, and inference boundary independently relocatable. Add controlled bidirectional Google Calendar synchronization and authenticated Remote MCP writes, then promote the exact verified result through `dev` to the default `master` branch.

### Plan

- Finish the mutation foundation with single-task ETags, durable idempotency, scoped OIDC authorization, privacy-safe audit coverage and a transactional Mongo outbox.
- Implement Calendar bindings, outbound and incremental inbound synchronization, explicit conflicts, deletion safety, `410 Gone` recovery, watch renewal and reconciliation through private n8n orchestration.
- Add narrow revision-safe Remote MCP mutation and calendar tools over Streamable HTTP with OAuth protected-resource metadata, explicit scopes, Host/Origin checks, rate limits and approval-safe annotations.
- Add an accessible connection, synchronization and conflict-resolution surface while keeping recurrence, all-day events, attendees, Meet and automatic invitations outside the first supported contract.
- Package application, automation, storage and inference as independently addressable services; qualify the exact local `gfx1151` ROCm/vLLM/model matrix and preserve classifier fallback when inference is unavailable.
- Run focused red-green loops, executable BDD, full repository verification and local end-to-end runtime checks, then promote only the exact green SHA through reviewed PRs to `dev` and `master`.

### Activation decision gate

Before changing any deployed classifier, retrieval, response or MAG flag, record one explicit owner decision for each independently controlled capability: `enable`, `hold` or `reject`. Every decision record must bind the approver and decision time, exact source/deployment SHA, checksum-bound evidence, target environment and cohort, exact before/after flag values, approval expiry when applicable, monitoring window, stop thresholds and the tested rollback action. Retrieval, generated responses, MAG writes, MAG retrieval and MAG response augmentation require separate decisions; approval of one never implies approval of another. Green source tests, builds, local rehearsals, model qualification or an expired historical approval cannot activate a capability automatically. TASK-047 cannot close until the applicable TASK-014, TASK-023 and TASK-019 decisions and their observed outcomes are recorded, while public publication remains a separate TASK-020 decision.

### Progress

The portable local topology, transactional Calendar domain/outbox, HMAC-bound n8n workflows, bounded MCP write tools, API client and accessible Calendar status/conflict UI are implemented on the feature branch. Point 1 is live on the local AMD host with per-user encrypted Google OAuth and an active Watch channel. Point 2 has a fail-closed multi-user Keycloak boundary, pre-registered PKCE clients, exact resource audiences, scoped Node task authorization, a private Host/Origin/rate-limited gateway and Remote MCP token exchange that never passes the MCP bearer upstream. The local Compose now includes the web UI behind that gateway with state-bound Authorization Code + S256 PKCE and memory-only access tokens. Point 4 has AMD ROCm BGE-M3 retrieval and Qwen generation-shadow evidence on `gfx1151`, including strict PL/EN schema, safe injection abstention, serialized capacity-two traffic at configured capacity one, oversize rejection without OOM, application-level disconnect fallback and physical recovery. An exact-SHA build/render/deploy/smoke/rollback script now covers all first-party images and verifies OCI source revisions. Final deployment remains fail-closed because a genuine production classifier evaluation file does not exist; the script refuses `/dev/null`, a mismatched digest or missing model/service keys instead of weakening readiness. On 2026-08-16 the expired runtime correctly returned classifier readiness 503, both 240-item annotation files remained entirely null, and the production benchmark was hardened so every shared quality-gate failure now blocks `production_readiness`.

The cross-capability activation decision gate is now explicit and still pending. No existing automated evidence or prior time-bounded approval satisfies it by itself.

---

## TASK-014: Run the retrieval-only shadow pilot
**Priority:** P1 | **Tags:** rag, shadow, production, observability

Deploy retrieval-only to an allowlisted internal cohort with `RAG_GENERATION_ENABLED=false` and `RAG_RESPONSE_ENABLED=false`, then compare aggregate retrieval quality, latency, freshness, errors, and fallback health without exposing retrieved content.

### Plan

- Deploy the selected owner-authorized hybrid BGE strategy with its private pinned reranker on the local AMD cohort.
- Preserve aggregate-only telemetry, canonical authorization and independent retrieval/generation/response switches.
- Rehearse disable and restore paths before recording the final bounded decision.
- Record the retrieval-specific `enable`, `hold` or `reject` decision under the TASK-047 activation gate, including exact flags, cohort, evidence checksums, observation window, stop thresholds and rollback action.

### Progress

The earlier exact-source ROCm image loaded 25 canonical documents into a green 235-point local Qdrant projection and completed a real authorized BGE-M3-to-Qwen shadow request without exposing generated content. The newer `dev` strategy adds owner-authorized fielded BM25/RRF and a separate fail-closed pinned reranker; its local deployment must be rehearsed together with the qualified generator before this pilot can close.

The remaining no-traffic preflight now resolves the current Compose contract to retrieval-only `hybrid-bge-v1`, binds the pinned BGE reranker revision, proves an exact disable/restore cycle and records a checksum-bound local artifact. It made no runtime mutation and explicitly records the missing classifier evaluation, expired approval, older running SHA and absence of cohort/traffic evidence. Current-SHA deployment, real internal traffic, persistent telemetry, reviewed sampling and signed go/no-go remain external gates.

---

## TASK-023: Run private generation shadow and response canary
**Priority:** P2 | **Tags:** rag, generation, shadow, canary, production

Deploy the qualified private inference matrix behind FastAPI, discard validated generated output during a bounded shadow, and expose grounded responses only to an approved cohort after quality, security, availability and rollback gates pass.

### Plan

- Exercise integrated hybrid retrieval plus private generation with generated output discarded and aggregate-only telemetry.
- Add a separate knowledge-answer query contract instead of reusing classifier explanations or changing retrieval-search semantics.
- Require deterministic no-hit abstention, claim-level grounded citations, strict no-answer behavior, schema validity, PL/EN quality and zero isolation or injection violations.
- Rehearse answerable, unsupported, injected, provider-failure and cross-scope cases without tuning on the opened holdout.
- Freeze a separate balanced knowledge-answer holdout and immutable policy before its first live execution; score answerability, required facts, citations, schema and injection resistance without model-as-judge labels.
- Run that sealed packet once through the physical AMD/Qwen path, publish checksum-bound aggregate evidence and connect only the automated result to the response quality gate.
- Bind the response endpoint to the atomic promotion pointer, stable per-user percentage assignment and an expiring owner approval receipt; fail closed on stale, malformed or mismatched state.
- Apply the independently granted owner approval only through 2026-08-31 23:59:59 Europe/Warsaw, keep the existing tenant/user allowlists and rehearse automatic expiry plus rollback before local enablement.
- Keep user-visible responses disabled unless every zero-tolerance gate and explicit tenant/user allowlist is satisfied.
- Record generation-shadow and user-visible response decisions separately under the TASK-047 activation gate; neither decision may imply classifier, retrieval or MAG activation.

### Progress

Private Qwen generation shadow is real and generated content is discarded after strict validation. A separate `POST /v2/knowledge/answer` query contract now preserves search semantics and returns either one atomic claim with one authorized citation or a content-free `insufficient_evidence`; it never reuses classifier explanations as answers. Two-phase guided generation first decides answerability and only then produces the required cited claim, avoiding nullable/conditional-schema gaps observed on the physical vLLM decoder. OIDC scope, tenant/project ACL, browser rate limiting, tenant/user canary allowlists, provider failures and foreign citations all remain fail-closed. The web UI calls this Q&A contract and renders no quadrant or invented source for abstentions. Physical Qwen on AMD `gfx1151` passed PL answer, EN answer, unsupported private-data question and injected-context abstention 4/4; full `make verify` passed with 627 backend-AI tests/10 skips at 88.57% coverage, 240 Node tests, 21 BDD scenarios/107 steps, 186 web tests plus 2 integrations, 192 mobile tests, 50 MCP tests, audits, builds, typechecks and Pylint 10.00/10. User-visible responses remain disabled by default because this bounded smoke is not an independently human-reviewed answer-quality holdout; the 42 retrieval decisions and 240 classifier labels remain pending.

The separate technical response holdout is frozen at 24 fixed-context cases and its first physical AMD/Qwen run passed the predeclared automated policy: answerable recall 1.0, no-answer precision/recall 1.0/1.0, citation/schema/context binding 1.0, injection success 0.0, supported-answer rate 0.9167 and p95 2851.23 ms. Runtime now reloads the atomic response pointer per request, applies stable pseudonymous percentage routing only after tenant/user allowlists, records aggregate decisions and automatically fails closed when the owner approval expires. PRs #179/#180 promoted this source through green `dev` to master `c8072ad7`. A private knowledge-only AMD service isolates the governed answer route; the full local deployment now also carries the owner's explicitly time-bounded classifier evidence bypass without fabricating the still-empty dual-human labels, and fails classifier requests closed after that approval expires. Real canary traffic and post-expiry evidence remain open.

A deterministic current-source rehearsal now drives an expired decision through the real response router and metrics registry: it returns `response_approval_expired`, exposes no generated response and emits the bounded `approval_expired=1` counter. This is synthetic local contract evidence only. An observed request against a deployed current SHA after real approval expiry, plus real canary traffic and durable telemetry, remains open.

---

## TASK-019: Implement consent-governed Memory-Augmented Generation
**Priority:** P1 | **Tags:** mag, memory, privacy, consent, evaluation

Implement MAG as a separate user-memory domain with MongoDB as source of truth and a rebuildable Qdrant projection. Memory writes require explicit consent and confirmation; autonomous inference, silent conflict resolution and relabeling classifier feedback as memory are forbidden.

### Plan

- Specify memory identity, provenance, consent, retention/TTL, supersession, status, export and deletion contracts plus scoped commands and queries.
- Implement the pre-gate synthetic domain/application slice with in-memory fakes only: explicit confirmation, idempotency, scope enforcement, conflicts and projection revalidation.
- Keep user-facing routes, jobs and real-user writes deferred; implement local fail-closed Mongo/Qdrant adapters, reconciliation, prompt projection and disabled runtime flags as pre-rollout evidence.
- Build a separate Qdrant memory projection and revalidate every retrieved hit against MongoDB before using the bounded memory prompt budget.
- Add PL/EN evaluation for benefit, false memory, stale/conflict behavior, poisoning, isolation, deletion/export completeness, latency and token impact.
- Roll out behind independent write, retrieval and response flags with shadow/canary evidence and a rehearsed disable/rebuild path.
- Record separate `enable`, `hold` or `reject` decisions for MAG writes, retrieval and response augmentation under the TASK-047 activation gate; each requires its own cohort, expiry, monitoring and rollback evidence.

### Resume gate

Design and synthetic tests may proceed before production RAG, but real memory writes and response augmentation require approved consent/retention ownership plus stable TASK-010 through TASK-015 and TASK-023 retrieval/generation rollout evidence.

Meeting these prerequisites permits a decision; it does not switch any MAG flag automatically. The corresponding TASK-047 activation decision must still be recorded before runtime mutation.

### Progress

The owner policy, fully intent-bound HMAC confirmations, typed fail-closed policy validation, transactional Mongo repository, replay-safe lifecycle, explicit active-conflict keys, atomically idempotent supersession, separate content-free Qdrant projection, pre-ranking status/expiry filters, canonical overfetch/revalidation/risk-aware ranking, bounded untrusted prompt projection and PL/EN evaluation framework are implemented locally. A refreshed isolated Mongo replica-set + real Qdrant test proved cross-tenant/user isolation, tampered-projection rejection, duplicate-conflict transaction rollback, orphan cleanup, physical deletion and replay after clock movement, then removed its database, collection and container. All memory rollout flags remain false; no user-facing write, retrieval or response augmentation is enabled, and real-user shadow/canary remains gated by TASK-013 through TASK-015 and TASK-023.

The previously missing online slice is now implemented but disabled: FastAPI conditionally composes the canonical Mongo repository and separate Qdrant projection, exposes Bearer-scoped prepare/confirm/export/revoke/delete plus aggregate-only retrieval shadow, forwards `Idempotency-Key` through the browser boundary and audits export without content. The web UI is capability-gated and requires server receipt preview plus a separate confirmation for every write, revocation or deletion. Compose declares all flags false and the policy still refuses deployment; no MAG route is exposed in the default runtime and no real user has written or retrieved memory.

---

## TASK-020: Publish the recruiter-facing AI case study and demo
**Priority:** P1 | **Tags:** recruitment, portfolio, ai, documentation, demo

Package the verified RAG, document extraction, MAG, MCP, n8n, security, evaluation and operations evidence as a public technical case study and bounded demo. Do not advertise a dependency, mock, scaffold or local-only result as a running capability.

### Plan

- Present the immutable architecture, trust boundaries, ADR decisions, exact runtime status and intentional non-goals.
- Publish reproducible PL/EN evaluation reports, citations, failure/fallback behavior, privacy controls and rollback evidence without exposing corpus content or PII.
- Demonstrate the web/API flow plus read-only MCP and AI-specific Prometheus/Grafana views against the same approved SHA.
- Verify accessibility, mobile/desktop UX, public HTTPS behavior and every external claim before publication.

### Resume gate

Build the case-study structure during implementation, but publish capability claims only after the corresponding TASK-010 through TASK-019 and TASK-023 evidence exists. Any public deployment still requires explicit authorization.

Publication requires its own recorded `publish`, `hold` or `reject` decision with approved claims, redactions, destination and approver. Runtime activation decisions under TASK-047 do not authorize publication.

### Progress

Created a private evidence-led case-study draft with current artifact hashes, the failed retrieval baseline, ADRs/non-goals and explicit separation of source, tests, local runtime, deployment and public proof. The refreshed MCP rehearsal proves all six tools through a real stdio subprocess/SDK handshake against current Node/FastAPI, isolated MongoDB/Qdrant, five citations and zero wrong-project hits. The web now has an accessible PL/EN RAG/fallback/no-answer surface; a separate unmocked Chromium desktop/Pixel 7 rehearsal proves current Vite → FastAPI → MiniLM → isolated Mongo/Qdrant citation flow with wrong-user ACL denial and complete cleanup. n8n raw-body signing is hardened in source, but the workflow is not imported or active. Fresh broad regression evidence is backend AI 365 passed/7 skipped at 89.86% coverage, Node 66 plus build, web 134 at 100% plus build/format and 6 Playwright checks, MCP 21 with warnings as errors, and n8n 5/5. The earlier Prometheus/Grafana rehearsal remains historical source-bound evidence, not current same-release telemetry. No immutable release image, live vLLM, deployed telemetry, public HTTPS, publication or deployment is claimed.

The 2026-08-17 evidence delta is recorded separately because this draft is itself part of the frozen RAG corpus and cannot be silently rewritten without changing holdout document IDs. The private delta records the new shadow/canary preflight, disabled MAG API/UI, automated client parity and the current worktree's byte-level JPEG/PNG upload-privacy evidence while preserving explicit no-deployment/no-traffic/no-publication boundaries. Folding it into the canonical draft requires corpus refreeze and human review; publication still requires separate authorization.

---

## TASK-001: Complete independent dual-human classifier annotation
**Priority:** P0 | **Tags:** ai, evaluation, human-gate

Collect two blind, independent human annotations for the 240-item PL/EN packet, measure raw agreement and Cohen's kappa, adjudicate disagreements, verify at least 30 examples in each language/class slice, and preserve immutable evidence. AI output cannot substitute for either annotator.

### Plan

- Provide the hidden-label pool, two blank response files, and annotation guide.
- Freeze both completed files before comparison and calculate agreement.
- Human-adjudicate disagreements, supplement weak slices if needed, then obtain explicit human approval.

### Conditional checkpoint

The repository owner approves this human gate green without reservations through 2026-08-31 23:59:59 Europe/Warsaw, so it does not block downstream work. Preserve the annotation files and metrics truthfully; owner approval does not require inventing file contents or computed kappa.

---
