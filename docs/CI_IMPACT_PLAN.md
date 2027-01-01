# CI impact planning

`ci-impact-plan/v1` selects test targets from the merge-base diff. Its JSON artifact is the audit record: it contains normalized rename/delete-aware changes, the selected multi-label targets and reasons, and a SHA-256 digest of the canonical planner input.

The planner fails closed to every target for `master`, `release/*`, the weekly schedule, workflow/action changes, lockfiles, Docker/Compose or deployment infrastructure, root build configuration, empty diffs, unknown paths/statuses, and planner or Git errors. `resolve-run-mode` is itself a stable required context, and every dependent required job uses an `always()` guard that fails unless the resolver succeeded and emitted a boolean target. Required component jobs are never omitted: an unaffected component job runs a short explicit `Not applicable` step and succeeds under its stable context name. Planner contracts run in every `security-lint` context; actionlint runs for full-CI inputs, production dependency audits run for the explicit `dependency-audit` target, and filesystem scanning runs for selected executable repository surfaces. Documentation-only changes retain the required context without reinstalling or rescanning unrelated dependencies.

The governed master-to-dev fast-forward publishes the `ci/master-exact-sha-reuse` status only after every required master push job is green. A later `dev` push may reuse that immutable exact-SHA evidence and emit successful not-applicable contexts instead of repeating the heavy matrix. Missing, malformed or inapplicable reuse evidence falls back to the normal fail-closed plan.

The dependency graph preserves the repository's real boundaries:

- backend Node HTTP, auth and task changes retain unit/coverage, executable Cucumber BDD, API-client, MCP, web integration/E2E, mobile and n8n consumer gates;
- web browser, CSRF and auth changes retain unit/coverage plus integration and Playwright;
- backend AI API, webhook, job and adapter changes retain AI, web, MCP and n8n contracts;
- shared contracts fan out across backends and consumers; API-client changes retain backend/client/browser/mobile compatibility;
- n8n changes retain signed-webhook, idempotency, retry and backend-AI job contracts;
- the whole mobile application tree and the directly imported shared API client select the Android release build because Metro bundles both into the APK;
- manifest changes retain the `dependency-audit` impact label and execute npm, backend Python, MCP lockfile and mobile policy audits; executable changes retain filesystem scanning, with fork PR SARIF retained as a normal artifact when code-scanning upload is not write-capable.

The `security-lint` job runs `.github/scripts/scan-filesystem.sh` on a clean checkout before installing application dependencies. Syft includes JavaScript development dependencies. Grype blocks HIGH and CRITICAL vulnerabilities and requires a valid database no older than 48 hours. Gitleaks scans the working tree and redacts secret evidence. Its default rules remain enabled. The exceptions in `.gitleaks.toml` require a specific rule, path and non-secret value (public revisions, checksum, container tag or synthetic JWT). Scanner errors and missing reports fail the gate. The workflow retains both SARIF files for 14 days.

The installers verify source archive checksums and build with a pinned Go toolchain. Recheck the archive and text library overrides in `install-gitleaks.sh` when upgrading Gitleaks. To reproduce locally on a clean checkout with Go, jq and curl installed, run `RUNNER_TEMP="$(mktemp -d)" .github/scripts/scan-filesystem.sh` with a fresh temporary directory.

An offline comparison against the npm and PyPI OSV databases found the same five distinct package/advisory pairs as Grype on the migration snapshot. Existing npm and Python audits remain independent. Revisit OSV if additional lockfiles or advisories expose a coverage gap.

The [release gate](RELEASE_BASE_IMAGES.md#release-security-evidence) separately scans every complete first-party production image, rejects findings at any severity, retains the vulnerability report and CycloneDX SBOM, and permits `docker push` only after the exact image passes.

This is dependency-aware layered/ports-and-adapters impact selection, not a claim that the monorepo implements CQRS or a fully hexagonal architecture.

## Measured baseline and savings boundary

GitHub Actions run `31489965518` on `dev` took about 9 minutes 4 seconds end to end. Its largest jobs were native Android at 521 seconds, frontend E2E at 233 seconds and backend AI at 217 seconds; Node was 45 seconds, mobile 47 seconds, web 31 seconds, integration 28 seconds and security 25 seconds. Those are observed baseline durations, not guaranteed future timings.

Planner tests prove that a documentation-only diff selects no component targets and that owned source changes avoid unrelated jobs. Run `31976746299` showed the selector reducing unaffected jobs to 2–5 seconds, while runs `31977628425` and `31977974655` repeated about 24.5 and 27.8 runner-minutes for the same SHA on `master` and `dev`. Exact-master reuse is intended to remove that second heavy execution, but its end-to-end saving remains unclaimed until a later synchronized GitHub run exercises the new status path. Gradle, Playwright, pip and uv cache benefits likewise remain measurement claims only when observed on comparable cache-hit runs.

## Local parity and delivery

Use Node from .nvmrc with its bundled npm (check packageManager in all five packages), Python 3.14, uv 0.11.17 and actionlint 1.7.11. Run .codex/check quick, .codex/check plan origin/dev, .codex/check changed or .codex/check full. Unknown targets use full verification. The npm audit includes development dependencies from Low upward. Expo generates the Gradle wrapper during prebuild. Both Android builds check its distribution before assembly with Java 17 and Android SDK 36.

Adapted from przemekp95/pipeline-templates at 658b1f6f94e739e5bf7bb7f9cca01f17584e072c. CI runs the canonical pipeline, toolchain, audit and AWS scopes. Component jobs run the full project commands in parallel, including formatting, builds, coverage, integration, BDD and lint. Every fresh full run executes .codex/verify in the AI job. Make runs at most three independent checks concurrently and sequences Prisma generation, BDD and type checking. Each browser shard uses a separate runner and disposable database. The stable E2E context requires the matrix to succeed.

For a merge into dev followed by promotion to master, the planner records the original targets. The resolver can satisfy them using a full, successful, first-attempt same-repository PR run from the past hour. It checks both merge parents, base ancestry, resulting tree, workflow, timestamps, mandatory job names and the successful full-verification step. The run summary links to the evidence. Missing or ambiguous evidence falls back to the original plan. Evidence must include both canonical verification and AWS synthesis. Plan validation and release preflight remain separate. The timing report measures from the original PR through the master push, including queue and review time. It does not activate production.
