# Generic immutable deployment

`deploy.sh` is the only application deployment adapter. It consumes the audited
`release-manifest.json`, maps the published repository digests into the
canonical `compose.yaml`, forces `APP_ENV=production` and `AUTH_MODE=oidc`, and
verifies the running OCI revision labels before recording the active manifest.

Prometheus scrapes itself, the AI service and Qdrant by default. The deployment
adapter adds `deploy/inference/compose.metrics.yaml` for the legacy AMD generator
that serves metrics at `inference:8000/metrics`. Gufo uses a different port.
For a manually composed vLLM stack, include the metrics overlay only when
that endpoint is available on the application network.

The target host must provide a private environment file and an explicit
`.eisenhower-deployment` ownership marker. Passing a third
`PRIVATE_RAG_ACTIVATION_RECEIPT` enables the private AMD provider profile.
`verify-private-rag.sh` first binds that receipt to the release SHA, response
image digest, corpus manifest, candidate collection, explicit cohort, enabled
generation/response flags and disabled MAG/memory/public-release state. The legacy AMD
generator and reranker use the same scanned exact-SHA
`backend-ai-response-rocm` digest with distinct pinned model commands and
separate required Hugging Face cache volumes mounted read-only. Neither service
publishes a host port, and the knowledge service waits for both authenticated
provider health checks before starting. Deployments without the third argument
keep the provider profile disabled and continue to use only the provider-neutral
`INFERENCE_BASE_URL`, `INFERENCE_API_KEY`, `INFERENCE_ALLOWED_HOSTS` contract.
n8n, Prometheus and Grafana are each mandatory private
services in that canonical graph; their consoles are exposed only at
`/admin/n8n/`, `/admin/prometheus/` and `/admin/grafana/` through the gateway's
Keycloak-backed `eisenhower-admin` role gate.

AWS ECS was removed from the supported contract because the historical action
only forced the current task definition to restart. It never bound a task
definition or running task to the requested release SHA/digests and therefore
could not prove deployment of the released artifacts.

`backup.sh` and confirmation-gated `restore.sh` preserve canonical Mongo data,
private audit/n8n/Grafana/identity/job volumes and the active immutable release
manifest with checksums. Backup deliberately quiesces stateful writers and the
identity database before copying SQLite/PostgreSQL-backed volumes, then restarts
the complete graph. Restore keeps those services stopped until replacement is
complete. Prometheus retention data is operational and rebuilt
from live scrape targets after restore. Qdrant is deliberately excluded because Mongo remains canonical;
the projection must be rebuilt or restored through the separately verified
Qdrant snapshot/reindex procedure before traffic acceptance.


## Private Gufo v36

For the owner-approved Qwen4-35B-A3B-Gufo profile the adapter adds
`compose.gufo.yaml` after the AMD stack (Compose with !override support).
The exact release must contain separate scanned `backend-ai-gufo-rocm` and
`backend-ai-response-rocm` digests, each with Trivy and SBOM hashes. The
first runs the authenticated Gufo entrypoint with the approved snapshot
volume mounted read-only at /mnt/models. The second runs the pinned BGE
reranker. Use the private gufo-server alias on port 18335 under /api/v1.
Set RAG_RETRIEVAL_STRATEGY=hybrid-gufo-v36 and KNOWLEDGE_PROMPT_VERSION=3.6.0.
Never point this profile at a development server. On failed rollout the
previous application manifest is restored with generation and responses
disabled. Verify recovery before authorizing a new activation.
