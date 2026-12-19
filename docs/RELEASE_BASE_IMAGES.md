# Release base image policy

Last reviewed: 2026-08-16

Readable version tags stay beside OCI index digests so maintainers can see the intended release line while Docker pulls immutable content. The digest is the release control; the tag is update context.

## Current supported release inputs

| Input | Current policy | Evidence limit |
| --- | --- | --- |
| Web build/development Node | `node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33` | The OCI index contains at least `linux/amd64` and `linux/arm64/v8`; both stages intentionally share it. |
| Web production Nginx | `nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8` | The OCI index contains at least `linux/amd64` and `linux/arm64/v8`. |
| Canonical MongoDB | Supply an approved digest through `MONGODB_IMAGE` | Mongo is canonical; refresh requires backup/restore rehearsal and runtime acceptance. |

These registry resolutions were checked on the review date. A digest fixes content; it does not prove vulnerability status, runtime compatibility, data migration safety or a successful target deployment.

Node build and production use Wolfi with Node 26.15.1-r0 from APK. AI uses Wolfi with Python 3.11 and the ROCm response runtime uses Python 3.14. Scan each final image independently.

## Controlled update procedure

1. Select a supported tag; do not remove the readable major/runtime tag.
2. Resolve its top-level multi-platform digest with `docker buildx imagetools inspect <tag>`.
3. Inspect `<tag>@sha256:<digest>` and confirm every supported platform, including `linux/amd64` and `linux/arm64/v8` where applicable. Never copy an architecture-specific child digest into a multi-arch release input.
4. Update every occurrence of the same base together. Run the web base-image policy test, build the web targets, and render canonical Compose for development and production.
5. Review upstream release notes and vulnerability results. Digest refreshes are normal dependency changes and require the usual tests and review; automation may open the change but must not bypass these gates.

## Deliberate non-pins and remaining gaps

- First-party release images are published only after the aggregate scan gate. `release-manifest.json` binds the exact master SHA to every registry RepoDigest and the checksums of its Trivy/SBOM evidence; `deploy/generic/deploy.sh` consumes those digests directly.
- The eighth first-party image, `backend-ai-response-rocm`, is one scanned exact-SHA provider artifact reused by the private AMD generator and reranker with separate pinned commands; building it is not physical model qualification or deployment.
- Infrastructure images in `compose.yaml` remain explicit environment inputs. Their digest qualification is separate from first-party image publication and must not be inferred from a successful application release.
- `deploy/inference/compose.nvidia.yaml` and `compose.amd.yaml` remain standalone provider stacks. Their hardware/model qualification and immutable provider image selection are separate physical gates, not application release claims.
