# TASK-068 private knowledge runtime

The opt-in knowledge-service strategy `RAG_RETRIEVAL_STRATEGY=hybrid-gufo-v36` binds the TASK-050 RRF + BGE-20 path and Gufo verifier. Use the frozen embedding identity in backend-ai/app/rag/task050_path.py, `KNOWLEDGE_PROMPT_VERSION=3.6.0`, `INFERENCE_MODEL=Qwen4-35B-A3B-Gufo`, and `INFERENCE_BASE_URL=http://gufo-server:18335/api/v1`. Supply inference and reranker credentials through the private secret store. Keep the optional extra knowledge review off.

## Before traffic

1. Require green CI on the exact master release, scanned generator and reranker identities, authenticated private networking and matching signed activation evidence. The existing single-image deployment cannot attest two distinct images. Never substitute a workstation loopback endpoint or reuse the original branch receipt.
2. Check the corpus manifest against source bytes and obtain owner approval for the final snapshot. Verify both canonical and projection counts, ACLs and rollback release identity.
3. Pair the fresh qualification and independent answer report with the exact deployed revision. Follow the signed shadow, canary and enabled transitions. Verify readiness, worker heartbeat, Polish and English answers with exact citations, missing evidence, injected instructions and cross-tenant denials at each transition.
4. On mismatch stop progression, disable responses and generation, restore the previous approved release and runtime pointer through the existing rollback procedure and repeat health and isolation checks.
