# TASK-068 private knowledge runtime

The opt-in knowledge-service strategy `RAG_RETRIEVAL_STRATEGY=hybrid-gufo-v36` binds the TASK-050 RRF + BGE-20 path and Gufo verifier. Use the frozen embedding identity in backend-ai/app/rag/task050_path.py, `KNOWLEDGE_PROMPT_VERSION=3.6.0`, `INFERENCE_MODEL=Qwen4-35B-A3B-Gufo`, and `INFERENCE_BASE_URL=http://gufo-server:18335/api/v1`. Supply inference and reranker credentials through the private secret store. Keep the optional extra knowledge review off.

## Before traffic

1. Require green CI on the exact master release, scanned generator and reranker identities, authenticated private networking and matching owner-approved activation evidence. Use the private Gufo overlay and separate scanned generator and reranker digests. The classic single-image path cannot attest this pair. Never substitute a workstation loopback endpoint or reuse the original branch receipt.
2. Check the corpus manifest against source bytes and obtain owner approval for the final snapshot. Verify both canonical and projection counts, ACLs and rollback release identity.
3. Pair the fresh qualification and independent answer report with the exact deployed revision. Follow the shadow, canary and enabled transitions using the [local activation receipt](ai-operations-automation.md#quality-drift-and-promotion). Verify readiness, worker heartbeat, Polish and English answers with exact citations, missing evidence, injected instructions and cross-tenant denials at each transition.
4. On mismatch stop progression, disable responses and generation, restore the previous approved release and runtime pointer through the existing rollback procedure and repeat health and isolation checks.

## Rebuilt Gufo

The release builds the Gufo 0.40.0 source archive at 37f2000f4a46aea9a63e481c1fa26c7b014d4f21 using its locked Nix inputs. Both HTTP crates use bytes 1.11.1. The runtime contains the release closure and a standard-library Go proxy, without the development SDK. The proxy checks all three weight files before starting the raw engine on container loopback. Only the authenticated models and chat routes are reachable.

For qualification run the exact image by ID as eisenhower-gufo-qualification, with a single read-only mount of the snapshot revision directory at /mnt/models and only 127.0.0.1:18336 mapped to container port 18335. Supply GUFO_QUALIFICATION_IMAGE_ID and GUFO_QUALIFICATION_KEY to the local qualification, independent validation and receipt checks. The latter must match the ephemeral INFERENCE_API_KEY of the qualification container. The approved production key stays separate. Recheck the release SHA, image identity, port bindings, model files and readiness before consuming a packet.

For a private deployment place the approved activation receipt on the owned deployment host under ~/.local/share/eisenhower/private-runtime/approvals/<release-sha>.json with mode 0600. The private_rag workflow input defaults to false. A registered, trusted deployment runner with the correct ownership marker or the authorized local deployment adapter is required. Do not copy a marker into an arbitrary checkout.
